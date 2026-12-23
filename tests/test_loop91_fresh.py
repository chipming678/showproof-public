"""Loop cycle-91 tests: fresh-eyes UX round 2 + wheel smoke.

Part A (installed-wheel smoke) was attempted for real: the wheel
built offline (`pip wheel --no-build-isolation --no-deps
--no-index`, showproof-0.3.0-py3-none-any.whl, 523,333 bytes), but
a system execution-risk notice on that build result barred
installing/running its content, so the fresh-venv install smoke
(help/check/lint/explain/doctor/init/mcp/entry-points/uninstall)
was NOT done and is not claimed here. What is pinned instead is
the static surface that smoke would exercise: pyproject entry
points, `python -m showproof`, and every subcommand's --help.

Part B walked the README as a first-time user in a scratch dir.
Confirmed defects fixed and pinned below: a directory passed as a
claim said "claim file not found"; an empty .json reported a JSON
parse error while an empty .yaml said "empty claim file"; a
plain-text claim got the cryptic "claim must be a mapping, got
str" with no next step; `verify-dir <file>` leaked a raw
"[Errno 20] Not a directory"; `--bundle <file>`,
`--bundle <file>/sub`, and `--junit <file>/x.xml` leaked raw
errno text with no hint which option caused it; and --junit /
--sarif reports were written silently (the bundle line set the
precedent of saying where output landed).

Deliberate behaviour pinned, not changed: no-args and unknown
subcommand exit 2 with usage (no traceback); the starter claim
FAILs exit 1 until placeholders are real; relative evidence
paths resolve against the claim file, and terminal output does
not leak absolute paths; README/docs links resolve in-repo
(fenced-code examples excluded) and the README Docs index lists
every docs/*.md; SKILL.md only names real subcommands/templates.
"""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
SUBCOMMANDS = ["doctor", "check", "fix", "watch", "init",
               "verify-dir", "badge", "explain", "lint", "interrogate", "prove", "log",
               "compare", "pr-comment", "completions", "draft-claim", "lock-inputs"]  # +compare (loop166)


def run(args, cwd):
    env = dict(os.environ, PYTHONPATH=SRC)
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", *args],
        cwd=cwd, env=env, capture_output=True, text=True,
        timeout=60)
    assert "Traceback (most recent call last)" not in \
        proc.stdout + proc.stderr, (
        args, proc.stdout, proc.stderr)
    return proc


def write_claim(tmp_path, checks=None):
    (tmp_path / "out.txt").write_text(
        "hello world, real output with enough bytes\n")
    claim = {"task": "t", "claim": "c", "checks": checks or [
        {"type": "file", "path": "out.txt",
         "contains": "hello world"}]}
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim))
    return path


# --- Part A static surface (install smoke blocked, see docstring)

def test_entry_points_declared_and_main_module_exists():
    pyproject = open(os.path.join(ROOT, "pyproject.toml")).read()
    for name, target in [
            ("showproof", "showproof.cli:main"),
            ("showproof-precommit", "showproof.precommit:main"),
            ("showproof-mcp", "showproof.mcp:main")]:
        assert f'{name} = "{target}"' in pyproject
    assert os.path.isfile(os.path.join(SRC, "showproof",
                                       "__main__.py"))


def test_top_help_and_version(tmp_path):
    proc = run(["--help"], tmp_path)
    assert proc.returncode == 0
    assert "examples:" in proc.stdout
    assert "exit codes: 0 PASS, 1 FAIL" in proc.stdout
    proc = run(["--version"], tmp_path)
    assert proc.returncode == 0
    assert proc.stdout.startswith("showproof ")


def test_every_subcommand_help_has_examples_and_exit_codes(tmp_path):
    for cmd in SUBCOMMANDS:
        proc = run([cmd, "--help"], tmp_path)
        assert proc.returncode == 0, cmd
        assert "examples:" in proc.stdout or \
            "install (then open a new shell):" in proc.stdout, cmd
        assert "exit codes:" in proc.stdout, cmd


def test_no_args_and_unknown_command_are_usage_errors(tmp_path):
    for args in ([], ["boguscmd"], ["check"], ["check", "x",
                                                  "--jsoon"]):
        proc = run(args, tmp_path)
        assert proc.returncode == 2, args
        assert "usage:" in proc.stderr, args


# --- Part B: common first-time mistakes

def test_directory_as_claim_says_so(tmp_path):
    (tmp_path / "sub").mkdir()
    for cmd in (["check", "sub"], ["explain", "sub"],
                ["lint", "sub"], ["fix", "sub"],
                ["badge", "sub"], ["check", "."]):
        proc = run(cmd, tmp_path)
        assert proc.returncode == 2, cmd
        assert "is a directory, not a claim file" in proc.stderr, cmd
        assert "not found" not in proc.stderr, cmd
        assert "verify-dir" in proc.stderr, cmd


def test_missing_claim_still_not_found(tmp_path):
    proc = run(["check", "missing.json"], tmp_path)
    assert proc.returncode == 2
    assert "missing.json: claim file not found" in proc.stderr


def test_empty_claim_same_message_every_extension(tmp_path):
    for name, body in [("e.json", ""), ("e.yaml", ""),
                       ("e.txt", ""), ("w.json", "  \n"),
                       ("w.yaml", "  \n")]:
        (tmp_path / name).write_text(body)
        proc = run(["check", name], tmp_path)
        assert proc.returncode == 2, name
        assert "empty claim file" in proc.stderr, name


def test_non_mapping_claim_names_the_fix(tmp_path):
    for name, body in [("t.txt", "hello"), ("s.json", '"hi"'),
                       ("n.json", "42")]:
        (tmp_path / name).write_text(body)
        proc = run(["check", name], tmp_path)
        assert proc.returncode == 2, name
        assert "claim must be a mapping" in proc.stderr, name
        assert "showproof init" in proc.stderr, name


def test_typo_field_and_wrong_type_messages(tmp_path):
    (tmp_path / "typo.json").write_text(json.dumps(
        {"task": "t", "claim": "c", "checks": [
            {"type": "file", "path": "x", "min_byte": 5}]}))
    proc = run(["check", "typo.json"], tmp_path)
    assert proc.returncode == 2
    assert "did you mean 'min_bytes'?" in proc.stderr
    (tmp_path / "wt.json").write_text(json.dumps(
        {"task": "t", "claim": "c", "checks": [
            {"type": "file", "path": 123}]}))
    proc = run(["check", "wt.json"], tmp_path)
    assert proc.returncode == 2
    assert "path must be a non-empty path string" in proc.stderr


def test_verify_dir_file_missing_and_empty(tmp_path):
    write_claim(tmp_path)
    proc = run(["verify-dir", "claim.json"], tmp_path)
    assert proc.returncode == 2
    assert "is a file, not a directory" in proc.stderr
    assert "showproof check claim.json" in proc.stderr
    assert "Errno" not in proc.stderr
    proc = run(["verify-dir", "nosuchdir"], tmp_path)
    assert proc.returncode == 2
    assert "no such directory: nosuchdir" in proc.stderr
    (tmp_path / "empty").mkdir()
    proc = run(["verify-dir", "empty"], tmp_path)
    assert proc.returncode == 2
    assert "no *claim*.json/yaml files in empty" in proc.stderr


def test_output_paths_blocked_by_file_no_errno_leak(tmp_path):
    write_claim(tmp_path)
    for args in (["check", "claim.json", "--bundle", "out.txt"],
                 ["check", "claim.json", "--bundle", "out.txt/sub"],
                 ["check", "claim.json", "--junit",
                  "out.txt/junit.xml"],
                 ["check", "claim.json", "--sarif",
                  "out.txt/x.sarif"]):
        proc = run(args, tmp_path)
        assert proc.returncode == 2, args
        assert "Errno" not in proc.stderr, args
        assert "not a directory" in proc.stderr, args


def test_junit_sarif_lines_terminal_only(tmp_path):
    write_claim(tmp_path)
    proc = run(["check", "claim.json", "--junit", "reports/j.xml",
                "--sarif", "reports/s.sarif"], tmp_path)
    assert proc.returncode == 0
    assert "JUnit report: reports/j.xml" in proc.stdout
    assert "SARIF report: reports/s.sarif" in proc.stdout
    assert (tmp_path / "reports" / "j.xml").is_file()
    assert (tmp_path / "reports" / "s.sarif").is_file()
    proc = run(["check", "claim.json", "--json", "--junit",
                "reports/j2.xml"], tmp_path)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["verdict"] == "PASS"


# --- Part B: the documented first-run flow

def test_init_starter_fails_then_real_claim_passes(tmp_path):
    proc = run(["init", "claim.json"], tmp_path)
    assert proc.returncode == 0
    assert "REPLACE_ME" in proc.stdout
    proc = run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 1
    assert "Verdict: FAIL" in proc.stdout
    assert "Proof strength:" in proc.stdout
    proc = run(["init", "claim.json"], tmp_path)
    assert proc.returncode == 2  # refuses to overwrite
    write_claim(tmp_path)
    proc = run(["check", "claim.json"], tmp_path)
    assert proc.returncode == 0
    assert "Verdict: PASS (1/1 checks passed" in proc.stdout


def test_init_templates_all_write_and_explain(tmp_path):
    for template in ("code", "video", "web", "api", "document",
                     "data"):
        name = f"tpl-{template}.json"
        proc = run(["init", name, "--template", template], tmp_path)
        assert proc.returncode == 0, template
        proc = run(["explain", name], tmp_path)
        assert proc.returncode == 0, template
        proc = run(["lint", name], tmp_path)
        assert proc.returncode == 1, template  # placeholders warn
    proc = run(["init", "x.json", "--template", "bogus"], tmp_path)
    assert proc.returncode == 2


def test_relative_evidence_resolves_against_claim_no_abs_leak(
        tmp_path):
    proj = tmp_path / "proj"
    proj.mkdir()
    write_claim(proj)
    proc = run(["check", "proj/claim.json"], tmp_path)
    assert proc.returncode == 0
    assert str(tmp_path) not in proc.stdout
    proc = run(["check", str(proj / "claim.json")], "/")
    assert proc.returncode == 0
    assert str(tmp_path) not in proc.stdout


# --- Part B: docs navigation and skill/CLI agreement

def _links_outside_fences(path):
    text = open(path).read()
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    for match in re.finditer(r'\]\(([^)]+)\)|src="([^"]+)"', text):
        yield match.group(1) or match.group(2)


def test_readme_and_docs_links_resolve():
    files = ["README.md", "examples/README.md", "CONTRIBUTING.md",
             "skills/showproof/SKILL.md"] + [
        os.path.join("docs", name)
        for name in sorted(os.listdir(os.path.join(ROOT, "docs")))
        if name.endswith(".md")]
    for rel in files:
        path = os.path.join(ROOT, rel)
        for link in _links_outside_fences(path):
            if link.startswith(("http", "#", "mailto:")):
                continue
            target = link.split("#")[0]
            if target:
                assert os.path.exists(
                    os.path.join(os.path.dirname(path), target)), \
                    (rel, link)


def test_readme_docs_index_lists_every_doc():
    readme = open(os.path.join(ROOT, "README.md")).read()
    for name in sorted(os.listdir(os.path.join(ROOT, "docs"))):
        if name.endswith(".md"):
            assert f"docs/{name}" in readme, name


def test_skill_names_only_real_subcommands_and_templates():
    skill = open(os.path.join(
        ROOT, "skills", "showproof", "SKILL.md")).read()
    named = set(re.findall(r"`showproof ([a-z][a-z-]*)", skill))
    assert named <= set(SUBCOMMANDS), named - set(SUBCOMMANDS)
    assert "code|video|web|api|document|data" in skill + open(os.path.join(ROOT,"skills","showproof","recipes","workflow.md")).read()


def test_examples_readme_commands_reference_real_claims():
    text = open(os.path.join(ROOT, "examples", "README.md")).read()
    for claim in re.findall(r"showproof check (examples/\S+)", text):
        assert os.path.isfile(os.path.join(ROOT, claim)), claim
