"""Template routing force: lint names the stronger template a
hand-written claim skipped; init --suggest answers in one compact
line; template-strength and strong bespoke claims are not nagged.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))

from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.templates import (TEMPLATE_NAMES, get_template,  # noqa: E402
                                 template_route_gap)


def _hand_code_claim():
    return parse_claim({
        "task": "word counter tool",
        "claim": "counts words, README numbers match, tests pass",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "path": "wordcount.py",
             "contains": "def main"},
            {"type": "command",
             "command": "python3 -m unittest discover -s tests",
             "stdout_contains": "Ran 3 tests"},
            {"type": "file", "path": "README.md",
             "contains": "7 total words"},
            {"type": "command",
             "command": "python3 wordcount.py sample.txt",
             "stdout_contains": "apple: 3"},
        ],
    })


def test_route_gap_names_code_template_and_missing_fields():
    gap = template_route_gap(_hand_code_claim().checks)
    assert gap["template"] == "code"
    assert gap["matched"] == 4
    assert "command:min_tests_passed" in gap["missing"]
    assert "file:min_bytes" in gap["missing"]


def test_lint_warns_template_route_with_restart_command():
    messages = [w["message"] for w in lint_claim(_hand_code_claim())]
    route = [m for m in messages if m.startswith("template route:")]
    assert len(route) == 1
    assert "code template is stronger" in route[0]
    assert "init claim.json --suggest" in route[0]
    # Compact: one line, token-cheap.
    assert "\n" not in route[0] and len(route[0]) < 220


def test_templates_themselves_never_route_warn():
    for name in TEMPLATE_NAMES:
        assert template_route_gap(
            get_template(name)["checks"]) is None, name


def test_small_and_unrelated_claims_not_nagged():
    assert template_route_gap(_hand_code_claim().checks[:2]) is None
    unrelated = [
        {"type": "archive", "path": "rel.zip", "min_members": 3},
        {"type": "diff", "path": "a.png", "baseline": "b.png",
         "max_changed_fraction": 0.1},
        {"type": "git", "path": ".", "clean": True},
    ]
    assert template_route_gap(unrelated) is None


def test_strong_bespoke_claim_not_nagged_by_lint():
    claim = _hand_code_claim()
    warnings = lint_claim(
        claim, strength={"score": 95, "weak": False,
                         "suggestions": []})
    assert not any(w["message"].startswith("template route:")
                   for w in warnings)


def test_init_suggest_one_compact_line(tmp_path):
    (tmp_path / "final.mp4").write_bytes(b"x")
    env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "init",
         str(tmp_path / "claim.json"), "--suggest"],
        capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert proc.returncode == 0, proc.stderr
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 1, proc.stdout
    assert lines[0].startswith("Suggested video template -> ")
    assert "showproof lint" in lines[0]
    claim = json.loads((tmp_path / "claim.json").read_text())
    assert any(c["type"] == "video" for c in claim["checks"])


def test_skill_routes_first():
    skill = open(os.path.join(
        ROOT, "skills", "showproof", "SKILL.md"),
        encoding="utf-8").read()
    # r3 review: map list before init, recipe before fill.
    # Skill-cut wording: same sequence, plain numbered steps.
    assert skill.index("Map the work") < \
        skill.index("Read one recipe") < \
        skill.index("Write `claim.json` last")
    assert "init claim.json --suggest" in skill
    workflow = open(os.path.join(
        ROOT, "skills", "showproof", "recipes",
        "workflow.md"), encoding="utf-8").read()
    assert "Template route stronger" in workflow


def test_absent_redundant_slots_alone_do_not_warn():
    # data+json+recount is real proof; template file/text slots
    # beside it are redundant padding, not skipped routing.
    checks = [
        {"type": "data", "path": "data.csv", "min_rows": 20,
         "columns": ["id"], "column_types": {"id": "int"}},
        {"type": "json", "path": "summary.json", "key": "rows",
         "equals": 20},
        {"type": "command", "command": "python3 recount.py",
         "stdout_contains": "20 rows"},
    ]
    assert template_route_gap(checks) is None
