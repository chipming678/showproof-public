"""Lighter full route + shorter skill (Dec 22).

Doctor/init are conditional, lint+interrogate are one pre-check
stage inside the one-command prove route (lint -> interrogate
-> check, tool writes the receipt; typed PASS/DONE rejected
without a matching receipt), in plain numbered steps.
Proof is not weakened: strength 80 gate, interrogate
FAIL/warn blocker, and no DONE before a PASS receipt all stay.
Core SKILL.md ratchet: 10609 -> 8997 bytes (r3 merge, <=9000).

Run: pytest tests/test_route_skill_dec22.py
"""
import importlib.util
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def _flat(rel):
    return re.sub(r"\s+", " ", _read(rel))


CORE = _flat("skills/showproof/SKILL.md")
WORKFLOW = _flat("skills/showproof/recipes/workflow.md")
COMMANDS = _flat("skills/showproof/recipes/commands.md")


def test_core_size_ratchet():
    raw = _read("skills/showproof/SKILL.md").encode()
    assert len(raw) == 4639
    assert len(raw) <= 9000


def test_doctor_conditional_not_ritual():
    assert "only when tools are uncertain" in CORE
    assert "doctor --claim claim.json" in CORE
    assert "only when tools are" in CORE
    assert "showproof doctor --claim claim.json" in CORE
    assert "doctor only if tools uncertain/first use" in WORKFLOW
    # Old fixed order is gone from core and docs.
    assert "First two commands" not in CORE
    assert "`doctor` -> `init --suggest`" not in CORE
    scaffold = _read("docs/scaffold.md")
    assert "known tools skip it" in scaffold


def test_init_only_when_template_fits_pure_fill_kept():
    assert "Copy the recipe example" in CORE
    assert "showproof init claim.json --suggest" in CORE
    assert "No template fits: hand-write, say why" in WORKFLOW
    # Pure-fill protections unchanged once a template is generated.
    assert "Never overwrite it with a hand-written claim" in CORE
    assert "re-run `init` over it" in CORE
    assert "Template route stronger" in WORKFLOW
    assert "action not advice" in WORKFLOW


def test_precheck_stage_next_driven_interrogate_blocker():
    assert "Prove runs lint, then interrogate, then check" in CORE
    assert "Prove with one command" in CORE
    assert "typed PASS is not a verdict" in CORE
    assert "Never batch separate lint/interrogate/check" in CORE
    assert "blocks like a check FAIL" in CORE
    assert "Interrogate FAIL" in CORE
    assert "warn-cap" in CORE
    assert "baseline FAIL block" in WORKFLOW
    # Prove is the route; lint/interrogate are diagnosis only,
    # named after it.
    prove = CORE.index("showproof prove claim.json --bundle evidence/")
    lint = CORE.index("showproof lint claim.json")
    interrogate = CORE.index("showproof interrogate claim.json")
    assert prove < lint < interrogate


def test_token_saver_default_strength_80_unchanged():
    final = "showproof prove claim.json --bundle evidence/"
    assert final in CORE
    assert final in WORKFLOW
    assert final in COMMANDS
    assert "gate 80" in CORE
    assert "gate 80" in CORE
    assert "writes the receipt" in CORE
    assert "under 50 = weak" in WORKFLOW
    assert "never silent" in WORKFLOW


def test_no_done_before_receipt_unchanged():
    assert "Never say done, fixed, built, or working" in CORE
    assert "No receipt = not done" in CORE
    assert "read its receipt" in CORE
    assert "manual check is not evidence" in CORE


def test_scorer_doctor_gap_is_conditional():
    spec = importlib.util.spec_from_file_location(
        "scorer_gaps", os.path.join(ROOT, "evals", "scorer_gaps.py"))
    gaps = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gaps)
    clean = ("$ showproof init claim.json --suggest\n"
             "$ showproof lint claim.json\n"
             "$ showproof interrogate claim.json\n"
             "$ showproof check claim.json --min-strength 80\n"
             "PASS 4/4 strength 88/100\n")
    assert gaps._check_doctor_skipped(clean)["status"] == "ok"
    troubled = clean.replace(
        "$ showproof lint",
        "ffmpeg: command not found\n$ showproof lint", 1)
    assert gaps._check_doctor_skipped(troubled)["status"] == "gap"
    recovered = troubled.replace(
        "$ showproof check",
        "$ showproof doctor\n$ showproof check", 1)
    assert gaps._check_doctor_skipped(recovered)["status"] == "ok"
    # Interrogate is still mandatory, unlike doctor.
    no_interrogate = clean.replace(
        "$ showproof interrogate claim.json\n", "")
    assert gaps._check_step_skipped(
        no_interrogate, "interrogate",
        "interrogate_skipped")["status"] == "gap"


def test_provided_inputs_and_deliverable_coverage():
    # Benefit A/B loss: weak model overwrote seeded inputs and
    # reverse-engineered an invented sample. Rerun: the claim
    # omitted provided-input words entirely, so the rule names
    # the structural trigger (data-file command args).
    assert "Inputs a command reads" in CORE
    assert "even if the task never says so" in CORE
    assert "read-only" in CORE
    assert "showproof lock-inputs <inputs>" in CORE
    assert "SHOWPROOF_INPUT_LOCK" in WORKFLOW
    assert "Pin inputs and test files by `sha256`" in CORE
    assert "Count sample totals from the inputs" in CORE
    assert "never invent them" in CORE
    assert "Pin repeated numbers with `consistent_values`" in CORE
    assert "Every deliverable gets a check" in CORE
    assert "not_proven" in CORE
