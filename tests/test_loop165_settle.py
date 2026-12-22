"""Loop 165 settle: bundle-dir "." vs bundle-interior reports.

CI round 7 found loop89's root-bundle test failing: bundle-dir
"." with the upload off exited 2 instead of PASS. Two contracts
collided, and the settle decides each on its merits:

- The workspace-root refusal guards the *upload* (publishing
  the whole workspace, .git included). With upload-bundle off
  there is nothing to publish, so "." stays the author's local
  choice -- provided no report output sits inside the bundle.
- The CLI round-5 bundle-interior rule (no non-canonical
  report output inside the bundle, exit 2 pre-check) guards
  the receipt: a report aimed inside can overwrite/append
  into bundle evidence after it was hashed. That applies
  whatever the bundle directory is, "." included, and
  $GITHUB_STEP_SUMMARY is not exempt -- an append into
  bundle/evidence/<copy> corrupts hashed bytes exactly like
  a replace does.

The stale test was the wrong side: its harness put
$GITHUB_STEP_SUMMARY inside the workspace root, i.e. inside
bundle ".", a shape a real runner never produces (the summary
is a runner-temp file outside the workspace). So the normal
user shape -- bundle-dir ".", upload off, summary outside --
works and is pinned PASS; the summary-inside shape stays
exit 2, now with an actionable message: the runner owns the
summary path, so the remedy names moving --bundle, not
"put it beside the bundle". A custom sarif/junit path inside
bundle "." is refused the same way; the canonical
junit.xml/showproof.sarif bundle-root slots (the Action
defaults) stay allowed. verify-dir follows the same contract.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.cli import main  # noqa: E402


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


def _workspace(directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "note.txt").write_text("hello", encoding="utf-8")
    (directory / "claim.json").write_text(json.dumps({
        "task": "t", "checks": [
            {"type": "file", "path": "note.txt",
             "contains": "hello"}]}), encoding="utf-8")
    return directory


def _run_action(workspace, summary, **env):
    shim = workspace / "bin"
    shim.mkdir(exist_ok=True)
    (shim / "showproof").write_text(
        f'#!/bin/sh\nexec "{sys.executable}" -m showproof "$@"\n',
        encoding="utf-8")
    os.chmod(shim / "showproof", 0o755)
    link = shim / "python"
    if not link.exists():
        os.symlink(sys.executable, link)
    output = summary.parent / "github-output.txt"
    output.write_text("", encoding="utf-8")
    summary.write_text("", encoding="utf-8")
    full_env = dict(
        os.environ,
        PATH=str(shim) + os.pathsep + "/usr/bin" + os.pathsep + "/bin",
        PYTHONPATH=os.path.join(ROOT, "src"),
        GITHUB_OUTPUT=str(output), GITHUB_STEP_SUMMARY=str(summary),
        CLAIM="claim.json", CLAIMS_DIR="", BUNDLE_DIR=".",
        MAX_AGE="", MIN_STRENGTH="", PROVE="false", LIGHT="false", NO_COMMANDS="", JOBS="",
        SARIF="", JUNIT="", UPLOAD_BUNDLE="false",
        ARTIFACT_NAME="showproof-evidence")
    full_env.update(env)
    proc = subprocess.run(
        ["/bin/bash", "-c", _step_script("Verify claim")],
        env=full_env, cwd=workspace, capture_output=True, text=True)
    outputs = dict(ln.split("=", 1) for ln in
                   output.read_text(encoding="utf-8").splitlines()
                   if "=" in ln)
    # strength/strength-gate outputs (loop193) are asserted
    # there; this round's exact dicts pin verdict/exit-code.
    outputs.pop("strength", None)
    outputs.pop("strength-gate", None)
    return proc, outputs, summary.read_text(encoding="utf-8")


# ------------------------------------------------------- Action --

def test_action_bundle_dot_upload_off_summary_outside_passes(
        tmp_path):
    # The normal hosted-runner shape: summary in runner temp,
    # outside the workspace; bundle "."; upload off.
    ws = _workspace(tmp_path / "ws")
    runner = tmp_path / "runner-temp"
    runner.mkdir()
    _, out, summary = _run_action(ws, runner / "summary.md")
    assert out == {"verdict": "PASS", "exit-code": "0"}, out
    # Bundle + canonical report slots land in the root.
    for name in ("index.html", "receipt.json", "receipt.md",
                 "junit.xml", "showproof.sarif"):
        assert (ws / name).is_file(), name
    assert "PASS" in summary


def test_action_bundle_dot_upload_off_summary_inside_refused(
        tmp_path):
    ws = _workspace(tmp_path / "ws")
    proc, out, summary = _run_action(ws, ws / "github-summary.md")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    # Named, actionable, pre-check: no bundle was written, and
    # the remedy moves the bundle (the runner owns the summary).
    assert "$GITHUB_STEP_SUMMARY" in proc.stderr, proc.stderr
    assert "sit inside it" in proc.stderr, proc.stderr
    assert "dedicated directory" in proc.stderr, proc.stderr
    assert "runner owns $GITHUB_STEP_SUMMARY" in proc.stderr
    assert not (ws / "index.html").exists()
    # The step still leaves its generic error note in the summary.
    assert "ERROR" in summary


def test_action_bundle_dot_upload_on_refused_regardless_of_summary(
        tmp_path):
    # The root refusal is upload-driven: summary placement
    # outside the workspace does not rescue an uploading ".".
    ws = _workspace(tmp_path / "ws")
    runner = tmp_path / "runner-temp"
    runner.mkdir()
    _, out, summary = _run_action(
        ws, runner / "summary.md", UPLOAD_BUNDLE="true")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert "workspace root" in summary, summary
    assert not (ws / "index.html").exists()


def test_action_bundle_dot_custom_report_inside_refused(tmp_path):
    # Another report output inside bundle "." (custom sarif
    # path in the workspace) is refused even with the summary
    # safely outside and the upload off.
    ws = _workspace(tmp_path / "ws")
    runner = tmp_path / "runner-temp"
    runner.mkdir()
    proc, out, _ = _run_action(
        ws, runner / "summary.md", SARIF="reports/out.sarif")
    assert out == {"verdict": "FAIL", "exit-code": "2"}, out
    assert "--sarif" in proc.stderr, proc.stderr
    assert "sit inside it" in proc.stderr, proc.stderr
    assert not (ws / "index.html").exists()


# ---------------------------------------------------------- CLI --

def _cli(args, capsys):
    try:
        code = main(args)
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    return code, out, err


def test_cli_bundle_dot_summary_shapes_pre_check(
        tmp_path, monkeypatch, capsys):
    ws = _workspace(tmp_path / "ws")
    # A command check proves refusal happens before any check.
    (ws / "claim.json").write_text(json.dumps({
        "task": "t", "checks": [
            {"type": "file", "path": "note.txt",
             "contains": "hello"},
            {"type": "command", "command": [
                sys.executable, "-c", "open('RAN', 'w').write('x')"]},
        ]}), encoding="utf-8")
    monkeypatch.chdir(ws)
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    args = ["check", "claim.json", "--bundle", ".",
            "--github-summary", "--no-history",
            "--junit", "./junit.xml",
            "--sarif", "./showproof.sarif"]
    monkeypatch.setenv("GITHUB_STEP_SUMMARY",
                       str(ws / "github-summary.md"))
    code, _, err = _cli(args, capsys)
    assert code == 2, err
    assert "$GITHUB_STEP_SUMMARY" in err
    assert "runner owns $GITHUB_STEP_SUMMARY" in err
    assert not (ws / "RAN").exists()
    assert not (ws / "index.html").exists()
    runner = tmp_path / "runner-temp"
    runner.mkdir()
    monkeypatch.setenv("GITHUB_STEP_SUMMARY",
                       str(runner / "summary.md"))
    code, out, err = _cli(args, capsys)
    assert code == 0, err
    assert "PASS" in out
    assert (ws / "index.html").is_file()
    assert "PASS" in (runner / "summary.md").read_text(
        encoding="utf-8")


def test_cli_verify_dir_bundle_dot_summary_shapes(
        tmp_path, monkeypatch, capsys):
    ws = tmp_path / "ws"
    claims = ws / "claims"
    claims.mkdir(parents=True)
    (ws / "note.txt").write_text("hello", encoding="utf-8")
    (claims / "a.claim.json").write_text(json.dumps({
        "task": "a", "checks": [
            {"type": "file", "path": "../note.txt",
             "contains": "hello"}]}), encoding="utf-8")
    monkeypatch.chdir(ws)
    monkeypatch.setenv("SHOWPROOF_NO_HISTORY", "1")
    args = ["verify-dir", "claims", "--bundle", ".",
            "--github-summary", "--no-history",
            "--junit", "./junit.xml",
            "--sarif", "./showproof.sarif"]
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(ws / "s.md"))
    code, _, err = _cli(args, capsys)
    assert code == 2, err
    assert "runner owns $GITHUB_STEP_SUMMARY" in err
    assert not (ws / "index.html").exists()
    runner = tmp_path / "runner-temp"
    runner.mkdir()
    monkeypatch.setenv("GITHUB_STEP_SUMMARY",
                       str(runner / "summary.md"))
    code, _, err = _cli(args, capsys)
    assert code == 0, err
    assert (ws / "index.html").is_file()


# --------------------------------------------------------- docs --

def test_docs_and_action_describe_settled_contract():
    docs = _read("docs/integrations.md")
    assert "never the workspace root" in docs
    assert '`bundle-dir: "."` is your local choice and works' in docs
    assert "runner-temp file outside the workspace" in docs
    assert "the runner owns the summary path" in docs
    action = _read("action.yml")
    assert "while upload-bundle is on, the" in action
    assert "With upload-bundle off, \".\" is allowed" in action
    assert "on hosted runners the" in action
    assert "While uploading," in action
