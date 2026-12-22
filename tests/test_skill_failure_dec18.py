"""Skill failure-recovery recipe pins (dec18 worker 4).

Static assertions only: the recipe exists, is discoverable from the
core SKILL.md routing table, and covers the full failure scope —
FAIL fix loop without weakening checks, strength<80 handling,
interrogate attack response, stale-receipt invalidation, exit 127
invocation retry, missing-tool honest paths, no manual-verification
substitute, honest non-claims wording. No package imports, no
network; runnable with pytest or directly:
    python3 tests/test_skill_failure_dec18.py
"""
import os
import re

ROOT = os.path.join(os.path.dirname(__file__), "..")
RECIPE = "skills/showproof/recipes/failure-recovery.md"


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _flat(text):
    return re.sub(r"\s+", " ", text)


def test_recipe_exists_and_is_routed_from_core():
    assert os.path.isfile(os.path.join(ROOT, RECIPE))
    core = _read("skills/showproof/SKILL.md")
    # Discoverable from the core routing table, not just on disk.
    table = core.split("## Step 5. Read one recipe", 1)[1]
    table = table.split("\n## ", 1)[0]
    assert "`recipes/failure-recovery.md`" in table
    row = [ln for ln in table.splitlines()
           if "failure-recovery" in ln][0]
    # Dec 22 readability rewrite condensed the row; the
    # interrogate/missing-tool routes live in the core steps
    # (interrogate STOP, doctor preflight) and the recipe.
    for trigger in ("FAIL", "weak strength", "stale",
                    "exit 127"):
        assert trigger in row, trigger


def test_fail_loop_fixes_cause_never_weakens():
    text = _flat(_read(RECIPE))
    assert "Read the failure verbatim" in text
    assert "Classify before fixing" in text
    assert "Fix the cause, then re-run the same claim" in text
    assert "Never weaken a check to pass" in text
    # The concrete weakening moves are named, not just the principle.
    for move in ("lowering `min_bytes`", "widening a numeric bound",
                 "deleting or commenting out the failing check",
                 "flipping `expect_exit`", "adding a skip/xfail",
                 "raising `max_age_seconds`",
                 "dropping `--min-strength`"):
        assert move in text, move
    # Check-wrong is the one legitimate edit, and it must be owned.
    assert "only case where editing a check after a FAIL" in text
    assert "at least as strong" in text
    # Exit 2 is claim/invocation error, never a pass.
    assert "Exit 2 is never a PASS" in text
    # Flaky PASS is not taken; unfixable FAIL is reported, not hidden.
    assert "Flaky is failing" in text
    assert "report the FAIL" in text


def test_strength_under_80_strengthen_once_or_justify():
    text = _flat(_read(RECIPE))
    assert "Under 50: do not report done" in text
    assert "strengthen once" in text
    assert "never pad the score" in text
    assert "Never accept a moderate PASS silently" in text
    assert "non-claims named" in text
    # Operator bar cannot be waived by the agent.
    assert "the bar is theirs, not yours to waive" in text


def test_interrogate_attack_response():
    text = _flat(_read(RECIPE))
    assert "showproof interrogate claim.json" in text
    for mutation in ("remove, empty, same-size filler swap",
                     "stale mtime, number flip"):
        assert mutation in text, mutation
    assert "false-PASS risk" in text
    assert "strengthen *that* check" in text
    assert "re-run `interrogate`, then `check`" in text
    assert "deleting the attacked check" in text
    assert "never dismiss a risk as" in text
    assert "--receipt evidence/receipt.json" in text
    assert "claim_hash" in text


def test_stale_receipt_invalidation():
    text = _flat(_read(RECIPE))
    assert "Any change to the work, the claim, or an evidence" in text
    assert "invalidates that receipt" in text
    assert "history, not proof of the current state" in text
    assert "`max_age_seconds` on file-backed" in text
    # Freshening tricks are refused, regeneration is the answer.
    assert "never by `touch`-ing the file" in text
    assert "regenerating the evidence" in text


def test_exit127_invocation_retry_ladder():
    text = _flat(_read(RECIPE))
    assert "exact invocation the task/environment gave you" in text
    assert "`python3 -m showproof`" in text
    assert "`.venv/bin/showproof`" in text
    assert "Install per `recipes/workflow.md`" in text
    assert "never deliver the work as done without a receipt" in text
    # 127 inside a command check is a different failure class.
    assert "inside* a command check" in text


def test_missing_tools_honest_paths():
    text = _flat(_read(RECIPE))
    assert "showproof doctor --claim claim.json" in text
    assert "A ready preflight is not a PASS" in text
    for tool in ("ffmpeg/ffprobe missing", "Chromium missing",
                 "pytest missing"):
        assert tool in text, tool
    assert "python3 -m pytest --version" in text
    assert "stdlib `unittest`" in text
    assert "zero tests ran" in text
    assert "never a skip, never a PASS" in text
    assert "Degraded fallback" in text


def test_no_manual_substitute_and_honest_wording():
    text = _flat(_read(RECIPE))
    assert "Manual verification never substitutes" in text
    assert "Convert the manual observation into a check" in text
    assert '"not proven", not "verified manually"' in text
    # Report templates for FAIL / blocked / moderate PASS exist.
    assert "Receipt: FAIL (4/6 checks)" in text
    assert "Blocked, no receipt" in text
    assert "proof strength 68/100" in text
    assert "Not proven:" in text
    for softener in ('"basically done"', '"should work"',
                     '"verified manually"', '"done except for the check"'):
        assert softener in text, softener
    # Theme: receipt not promise, stated up front.
    assert "A receipt is proof, not a promise" in text


def test_faq_points_at_recipe():
    faq = _flat(_read("docs/faq.md"))
    assert "recipes/failure-recovery.md" in faq
    assert "never weaken a check" in faq


if __name__ == "__main__":
    for _name, _fn in sorted(list(globals().items())):
        if _name.startswith("test_"):
            _fn()
            print("ok", _name)
