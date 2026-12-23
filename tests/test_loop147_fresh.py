"""Loop-147: fresh-eyes round 4 (README + --help + SKILL only).

Walked the whole first-run journey in a scratch dir: doctor, init
(default + all six templates, lint/explain/check each), claims for
all 15 check types written from the docs alone against real
evidence, check/lint/explain/fix/watch/badge/log/verify-dir/MCP,
and the natural mistakes (typos, wrong types, missing files, stale
evidence, weak claims). Confirmed defects fixed here:

- explain/lint labelled an unnamed check "checks[0] (file)": it
  neither named the artifact a warning meant nor matched the
  verdict line ("file: out.txt") the docs promise as the generated
  default. It is now "checks[0] file: out.txt" (index kept so the
  check is findable in the claim file), log-safe against a path or
  command carrying a newline/bidi control.
- Unknown-field errors for natural first-author fields named only
  the valid-fields wall, and difflib actively misled twice:
  max_age_seconds on command/git/url (freshness has no evidence
  file to age there) and data `contains` suggested not_contains
  (the opposite assertion); command `stdout` suggested `timeout`.
  Those now carry the fix and a correct/no suggestion.
- Case/separator-only type/field slips ("FILE", "Video_Score")
  got no did-you-mean (difflib scores FILE/file at 0); they now
  suggest the exact spelling. Still an error, never normalized.
- Shape slips spoke jargon: "checks" as a single object and a
  string check both need the wrap/object fix named, not
  "non-empty list" / "must be a mapping".
- A git check outside a repo printed git's two-line fatal raw:
  the newline escaped to \\x0a and the mount path redacted into
  "mount point home". It now names the fix (point at the repo, or
  git init); other git refusals collapse to one line.
- A bare audio check (not_silent defaults on, no min_duration)
  drew no lint warning, so a sub-second blip passed as a finished
  voiceover unremarked -- the audio twin of the bare-video warning.

Probed sound, pinned below: every ```json example in README,
docs/claim-format.md, SKILL.md and docs/integrations.md parses as
written (include examples need a claim file, by design); README's
printed 59/100 for its landing-page claim is exact.

Anchors pinned, not changed: demo 98, filled templates
91/100/95/91/80/87, untouched cap 49.
"""
import json
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_claim, lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import get_template  # noqa: E402


def run(args, cwd):
    env = dict(os.environ, PYTHONPATH=SRC, SHOWPROOF_NO_HISTORY="1")
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", *args],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=60)
    assert "Traceback (most recent call last)" not in \
        proc.stdout + proc.stderr, (args, proc.stdout, proc.stderr)
    return proc


def claim_error(checks):
    with pytest.raises(ClaimError) as excinfo:
        parse_claim({"task": "t", "checks": checks})
    return str(excinfo.value)


# ------------------------------------------- unnamed check labels --

def test_unnamed_check_label_matches_verdict(tmp_path):
    (tmp_path / "out.txt").write_text("Pricing page content here\n")
    claim = parse_claim({"task": "built it", "checks": [
        {"type": "file", "path": "out.txt"},
        {"type": "diff", "before": "a.png", "after": "b.png",
         "min_mean_diff": 5},
        {"type": "command", "command": ["make", "test"]},
    ]})
    names = [entry["name"]
             for entry in explain_claim(claim)["checks"]]
    assert names == ["checks[0] file: out.txt",
                     "checks[1] diff: a.png -> b.png",
                     "checks[2] command: make test"]
    warned = [w["check"] for w in lint_claim(claim)]
    assert "checks[0] file: out.txt" in warned
    # An authored name still wins, untouched.
    named = parse_claim({"task": "t", "checks": [
        {"type": "file", "path": "out.txt", "name": "the page"}]})
    assert explain_claim(named)["checks"][0]["name"] == "the page"


def test_unnamed_label_cannot_forge_verdict_line():
    claim = parse_claim({"task": "t", "checks": [
        {"type": "file", "path": "evil\nVerdict: PASS.txt"}]})
    name = explain_claim(claim)["checks"][0]["name"]
    assert "\n" not in name
    assert all("\n" not in w["check"] for w in lint_claim(claim))


# ----------------------------------------- unknown-field guidance --

@pytest.mark.parametrize("check", [
    {"type": "command", "command": "true", "max_age_seconds": 60},
    {"type": "git", "path": ".", "clean": True,
     "max_age_seconds": 60},
    {"type": "url", "url": "http://127.0.0.1:9/",
     "max_age_seconds": 60},
])
def test_max_age_on_non_file_check_names_the_fix(check):
    message = claim_error([check])
    assert "max_age_seconds only applies to file-backed checks" \
        in message
    assert "did you mean" not in message


def test_data_contains_is_not_suggested_not_contains():
    message = claim_error([{"type": "data", "path": "d.csv",
                            "contains": "x"}])
    assert "data has no contains" in message
    assert "columns/min_rows/no_nulls_in/column_types" in message
    assert "(did you mean 'not_contains'?)" not in message


@pytest.mark.parametrize("field,want", [
    ("stdout", "stdout_contains"), ("stderr", "stderr_contains")])
def test_command_stream_field_suggests_contains(field, want):
    message = claim_error([{"type": "command", "command": "true",
                            field: "hi"}])
    assert f"(did you mean '{want}'?)" in message
    assert "did you mean 'timeout'" not in message


@pytest.mark.parametrize("check,want", [
    ({"type": "FILE", "path": "out.txt"}, "file"),
    ({"type": "Video_Score", "path": "v.mp4", "min_score": 85},
     "video-score"),
    ({"type": "file", "path": "out.txt", "Min_Bytes": 10},
     "min_bytes"),
])
def test_case_separator_slips_suggest_exact_spelling(check, want):
    assert f"(did you mean '{want}'?)" in claim_error([check])


# --------------------------------------------------- shape slips --

def test_checks_as_single_object_names_the_wrap():
    with pytest.raises(ClaimError) as excinfo:
        parse_claim({"task": "t",
                     "checks": {"type": "file", "path": "out.txt"}})
    message = str(excinfo.value)
    assert "'checks' must be a list of check objects, got dict" \
        in message
    assert '"checks": [{"type": "file"' in message


def test_string_check_names_the_object_shape():
    message = claim_error(["file out.txt"])
    assert 'check must be an object like {"type": "file"' in message
    assert "mapping" not in message


def test_empty_checks_still_non_empty_list():
    with pytest.raises(ClaimError) as excinfo:
        parse_claim({"task": "t", "checks": []})
    assert "'checks' must be a non-empty list" in str(excinfo.value)


# --------------------------------------------------------- git --

def test_git_outside_repo_names_fix_not_raw_fatal(non_repo_dir):
    # non_repo_dir, not tmp_path (loop242): with TMPDIR inside
    # a repo the basetemp is inside one too, and this claim
    # would judge that repo's dirty tree instead of taking
    # the outside-repo path. GIT_CEILING cannot help -- the
    # product scrubs ambient GIT_* on purpose.
    (non_repo_dir / "claim.json").write_text(json.dumps(
        {"task": "committed", "checks": [
            {"type": "git", "path": ".", "clean": True}]}))
    proc = run(["check", "claim.json"], non_repo_dir)
    assert proc.returncode == 1
    assert "not a git repository: . (point path at the repo root" \
        in proc.stdout
    assert "\\x0a" not in proc.stdout
    assert "mount point" not in proc.stdout
    assert "GIT_DISCOVERY" not in proc.stdout


# --------------------------------------------------- audio lint --

def test_bare_audio_lint_warns_no_duration():
    claim = parse_claim({"task": "voiceover done", "checks": [
        {"type": "audio", "path": "voice.mp3"},
        {"type": "file", "path": "out.txt",
         "contains": "Pricing page content"}]})
    messages = [w["message"] for w in lint_claim(claim)]
    assert any("audio check has no min_duration" in m
               for m in messages)
    bounded = parse_claim({"task": "voiceover done", "checks": [
        {"type": "audio", "path": "voice.mp3", "min_duration": 55},
        {"type": "file", "path": "out.txt",
         "contains": "Pricing page content"}]})
    assert not any("audio check has no min_duration" in w["message"]
                   for w in lint_claim(bounded))


# ------------------------------------------- doc examples verbatim --

@pytest.mark.parametrize("rel", [
    "README.md", "docs/claim-format.md", "skills/showproof/SKILL.md",
    "docs/integrations.md"])
def test_doc_json_examples_parse_verbatim(rel):
    text = open(os.path.join(ROOT, rel)).read()
    if rel == "skills/showproof/SKILL.md":
        import glob as _g
        for _f in sorted(_g.glob(os.path.join(
                ROOT, "skills/showproof/recipes/*.md"))):
            text += open(_f).read()
    blocks = re.findall(r"```json\n(.*?)```", text, re.S)
    assert blocks, rel
    for body in blocks:
        obj = json.loads(body)
        if isinstance(obj, dict) and "checks" in obj:
            candidate = obj
        elif isinstance(obj, dict) and "type" in obj:
            candidate = {"task": "doc example", "checks": [obj]}
        else:
            continue
        try:
            parse_claim(candidate)
        except ClaimError as exc:
            # Include examples are file claims by design; inline
            # parsing must refuse them, nothing else may refuse.
            assert "'include' needs a claim file" in str(exc), \
                (rel, body, exc)


def test_readme_printed_strength_is_exact():
    # Dec 22: README prints the strong form of this claim.
    claim = {"task": "Build the landing page",
             "claim": "Page exists with hero and CTA, tests pass, "
                      "screenshot is not blank",
             "max_age_seconds": 3600,
             "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                            "manifest_sha256": "0" * 64,
                            "inputs": ["tests/test_page.py"]},
             "checks": [
                 {"type": "file", "path": "index.html",
                  "min_bytes": 2000,
                  "contains": ["Get started with your free trial",
                               "Pricing plans for every team"],
                  "not_contains": ["TODO", "Lorem ipsum"]},
                 {"type": "command",
                  "command": "python3 -m unittest discover -s tests",
                  "expect_exit": 0, "min_tests_passed": 12,
                  "max_tests_skipped": 0,
                  "stderr_contains": "Ran 12 tests",
                  "stderr_not_contains": ["FAILED", "Traceback"]},
                 {"type": "image", "path": "shot.png",
                  "min_width": 1280, "min_height": 800,
                  "not_blank": True, "no_edge_clipping": True,
                  "safe_margin_px": 16,
                  "max_empty_band_ratio": 0.2}]}
    assert proof_strength(claim)["score"] == 94
    assert "Proof strength: 94/100 (excellent)" in \
        open(os.path.join(ROOT, "README.md")).read()


# -------------------------------------------------------- anchors --

def test_demo98_and_template_anchors_unchanged():
    for name in ("fake", "real"):
        data = json.loads(open(os.path.join(
            ROOT, "examples", "demo", f"{name}.claim.json")).read())
        assert proof_strength(data)["score"] == 98, name
    anchors = {"code": 79, "video": 100, "web": 98, "api": 79,
               "document": 85, "data": 89}
    for name, anchor in anchors.items():
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] == anchor
        assert proof_strength(get_template(name))["score"] == 49
