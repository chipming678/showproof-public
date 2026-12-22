"""Loop-294: fresh-eyes round 10 (README + SKILL.md only).

Walked cold: install-from-source docs, init each template, first
claim from scratch, check/lint/explain/badge/badge --check/
compare/doctor --claim/fix/watch/verify-dir/log --trend, every
--help against behaviour, completions vs real flags, exit codes.

Stumbles fixed here:

- Output confirmations for paths outside the cwd printed the
  redacted bare name as if relative (`--bundle ../evidence`
  confirmed "Evidence bundle: evidence/index.html", a path that
  does not exist in the cwd). Bundle/JUnit/SARIF/badge lines now
  carry init's "(outside the working directory; shown by name
  only)" qualifier, README snippet included.
- Claim-load errors for the classic first-claim mistakes named
  no fix: empty/comment-only claim, JSON comments/trailing
  commas/single quotes, YAML in a .json name, pretty JSON in a
  .yaml name, and a non-claim file (badge.svg) sniffed as YAML.
  Each now names the next step / rename.
- `badge --label ""` (or blank) rendered a degenerate badge
  (aria-label ": PASS...") instead of erroring like other bad
  labels; `badge --check` on a non-badge died as a bare
  "not well-formed XML" with no file or fix; `compare` on an
  SVG blamed strict JSON. All three name the fix now.
- Bare `showproof` answered usage + "arguments are required"
  with no next step; it now shows the full help (examples) on
  stderr, still exit 2.
- Template lint "[error]" lines read as "claim invalid"; lint
  help/README/footer now say errors are advice (exit 1, runs
  nothing), and install.sh next steps start with doctor/init
  instead of checking a claim.json that does not exist yet;
  README Install names ./install.sh.

Probed sound, pinned below: anchors demo 98 / junk 100 /
templates 91/100/95/91/80/87 / raw cap 49.
"""
import json
import os
import re
import subprocess
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from showproof.claim import load_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402


def _run(args, cwd, timeout=60):
    env = dict(os.environ, PYTHONPATH=SRC)
    return subprocess.run(
        [sys.executable, "-m", "showproof", *args], cwd=cwd, env=env,
        capture_output=True, text=True, timeout=timeout)


def _claim(tmp_path, name="claim.json"):
    (tmp_path / "x.txt").write_text("hello world hello\n")
    (tmp_path / name).write_text(json.dumps(
        {"task": "fresh journey", "claim": "work is real",
         "max_age_seconds": 3600,
         "checks": [{"type": "file", "path": "x.txt",
                     "contains": "hello world"}]}))


# ------------------------------------------- outside-cwd output paths --

def test_check_bundle_outside_cwd_is_qualified(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    _claim(work)
    proc = _run(["check", "claim.json", "--no-history",
                 "--bundle", "../evidence",
                 "--junit", "../j.xml",
                 "--sarif", "../r.sarif"], work)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # Outside-cwd paths are name-only: the bundle directory name
    # itself is not echoed (path-leak hardening), only index.html.
    for line in ("Evidence bundle: <outside working directory>"
                 "/index.html",
                 "JUnit report: j.xml", "SARIF report: r.sarif"):
        assert line in proc.stdout, proc.stdout
    assert proc.stdout.count(
        "(outside the working directory; shown by name only)") == 3
    # The bundle really landed outside, not in the cwd.
    assert (tmp_path / "evidence" / "index.html").exists()
    assert not (work / "evidence").exists()


def test_check_bundle_inside_cwd_unqualified(tmp_path):
    _claim(tmp_path)
    proc = _run(["check", "claim.json", "--no-history",
                 "--bundle", "evidence/"], tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Evidence bundle: evidence/index.html" in proc.stdout
    assert "outside the working directory" not in proc.stdout


def test_badge_output_outside_cwd_is_qualified(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    _claim(work)
    proc = _run(["badge", "claim.json", "--no-history",
                 "-o", "../badge.svg"], work)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "-> badge.svg (outside the working directory" \
        in proc.stdout
    assert "README: ![showproof](badge.svg) " \
        "(outside the working directory" in proc.stdout


# ------------------------------------------------- claim-load hints --

def test_empty_and_comment_only_claims_name_next_step(tmp_path):
    (tmp_path / "empty.json").write_text("")
    (tmp_path / "notes.yaml").write_text("# my claim goes here\n")
    for name in ("empty.json", "notes.yaml"):
        proc = _run(["check", name], tmp_path)
        assert proc.returncode == 2, name
        assert "empty claim file" in proc.stderr, proc.stderr
        assert "showproof init" in proc.stderr, proc.stderr
    assert "nothing but comments" in _run(
        ["check", "notes.yaml"], tmp_path).stderr


def test_json_mistakes_name_their_fix(tmp_path):
    cases = {
        "comment.claim.json": (
            '// mine\n{"checks": []}', "JSON has no comments"),
        "comma.claim.json": (
            '{"checks": [{"type": "file", "path": "x",}],}',
            "no trailing commas"),
        "quotes.claim.json": (
            "{'checks': []}", "double quotes, not single"),
        "yaml.claim.json": (
            "task: t\nchecks:\n  - type: file\n    path: x\n",
            "looks like YAML in a .json file"),
    }
    for name, (body, hint) in cases.items():
        (tmp_path / name).write_text(body)
        proc = _run(["check", name], tmp_path)
        assert proc.returncode == 2, name
        assert "invalid JSON" in proc.stderr, proc.stderr
        assert hint in proc.stderr, (name, proc.stderr)


def test_pretty_json_in_yaml_name_names_rename(tmp_path):
    (tmp_path / "claim.yaml").write_text(json.dumps(
        {"task": "t", "checks": [{"type": "file", "path": "x"}]},
        indent=2))
    proc = _run(["check", "claim.yaml"], tmp_path)
    assert proc.returncode == 2
    assert "pretty-printed JSON in a YAML-named file" \
        in proc.stderr
    assert "rename it .json" in proc.stderr


def test_non_claim_file_as_claim_names_sniffing(tmp_path):
    (tmp_path / "badge.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg">\n'
        '  <title>showproof: PASS</title>\n</svg>\n')
    proc = _run(["doctor", "--claim", "badge.svg"], tmp_path)
    assert proc.returncode == 2
    assert "not a .json/.yaml claim name" in proc.stderr
    assert "showproof init claim.json" in proc.stderr


# ------------------------------------------------------------- badge --

def test_badge_blank_label_is_usage_error(tmp_path):
    _claim(tmp_path)
    for label in ("", "   "):
        proc = _run(["badge", "claim.json", "--no-history",
                     "--label", label], tmp_path)
        assert proc.returncode == 2, label
        assert "--label must not be empty or blank" in proc.stderr
        assert "<svg" not in proc.stdout


def test_badge_check_non_badge_names_file_and_fix(tmp_path):
    _claim(tmp_path)
    proc = _run(["badge", "claim.json", "--check", "claim.json"],
                tmp_path)
    assert proc.returncode == 2
    assert "not well-formed XML: claim.json" in proc.stderr
    assert "regenerate it, never hand-edit" in proc.stderr


def test_compare_non_json_names_expected_receipt(tmp_path):
    (tmp_path / "badge.svg").write_text("<svg></svg>\n")
    proc = _run(["compare", "badge.svg", "badge.svg"], tmp_path)
    assert proc.returncode == 2
    assert "not a receipt (not JSON at all): badge.svg" \
        in proc.stderr
    assert "check --bundle" in proc.stderr
    # JSON-looking but broken keeps the strict-JSON wording.
    (tmp_path / "bad.json").write_text('{"verdict": "PASS",}')
    proc = _run(["compare", "bad.json", "bad.json"], tmp_path)
    assert proc.returncode == 2
    assert "not valid strict JSON" in proc.stderr


# --------------------------------------------------------- bare CLI --

def test_no_args_shows_help_examples_exit_2(tmp_path):
    proc = _run([], tmp_path)
    assert proc.returncode == 2
    assert "usage:" in proc.stderr
    assert "examples:" in proc.stderr
    assert "showproof doctor" in proc.stderr
    assert "showproof init claim.json" in proc.stderr
    assert proc.stdout == ""


# -------------------------------------------------------------- lint --

def test_template_lint_errors_explained_as_advice(tmp_path):
    proc = _run(["init", "claim.json", "--template", "code"],
                tmp_path)
    assert proc.returncode == 0, proc.stderr
    proc = _run(["lint", "claim.json"], tmp_path)
    assert proc.returncode == 1, proc.stdout
    assert "[error]" in proc.stdout
    # Advice-only clarification rides the next-step line now,
    # which also names the exact re-run command (weak-model
    # loop fix, Dec 21) instead of pointing at `check`.
    assert "advice only" in proc.stdout
    assert "cannot prove yet" in proc.stdout
    assert "next: fix [error]s first" in proc.stdout
    assert "showproof lint claim.json" in proc.stdout
    proc = _run(["lint", "--help"], tmp_path)
    assert proc.returncode == 0
    assert "warnings/errors" in proc.stdout


def test_install_docs_and_next_steps():
    with open(os.path.join(ROOT, "README.md")) as fh:
        readme = fh.read()
    assert "./install.sh" in readme
    with open(os.path.join(ROOT, "install.sh")) as fh:
        installer = fh.read()
    # Next steps name $SHOWPROOF_CMD (bare showproof, or the full
    # scripts-dir path when it is not on PATH yet), doctor first.
    assert "$SHOWPROOF_CMD doctor" in installer
    assert "$SHOWPROOF_CMD init claim.json" in installer


def test_mcp_fallback_hints_match_engine(tmp_path):
    # The builtin fallback mirrors load_claim's words exactly,
    # new hints included.
    from showproof import mcp
    from showproof.claim import ClaimError
    cases = {
        "empty.json": "",
        "comma.claim.json": '{"checks": [{"type": "file",}],}',
        "claim.yaml": json.dumps(
            {"task": "t",
             "checks": [{"type": "file", "path": "x"}]}, indent=2),
        "badge.svg": "<svg>\n  <title>x</title>\n</svg>\n",
    }
    for name, body in cases.items():
        path = tmp_path / name
        path.write_text(body)
        try:
            load_claim(str(path))
            raise AssertionError(name)
        except ClaimError as exc:
            engine = str(exc)
        try:
            mcp._load_claim({"claim_path": str(path)})
            raise AssertionError(name)
        except ValueError as exc:
            assert str(exc) == engine, name


# -------------------------------------------------------------- anchors --

def test_anchors_unchanged():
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
        assert junk["score"] == 100, junk
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        assert proof_strength(get_template(name))["score"] == 49
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] \
            == exact[name]
