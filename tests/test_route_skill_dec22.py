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
    assert len(raw) == 8997
    assert len(raw) <= 9000


def test_doctor_conditional_not_ritual():
    assert "Doctor only when it can change something" in CORE
    assert "first use, just installed, tools uncertain" in CORE
    assert "Known tools: skip it" in CORE
    assert "showproof doctor --claim claim.json" in CORE
    assert "doctor only if tools uncertain/first use" in WORKFLOW
    # Old fixed order is gone from core and docs.
    assert "First two commands" not in CORE
    assert "`doctor` -> `init --suggest`" not in CORE
    scaffold = _read("docs/scaffold.md")
    assert "known tools skip it" in scaffold


def test_init_only_when_template_fits_pure_fill_kept():
    assert "Claim skeleton first — template when it adds checks" in CORE
    assert "showproof init claim.json --suggest" in CORE
    assert "No template fits? Hand-write from spec, say why" in CORE
    # Pure-fill protections unchanged once a template is generated.
    assert "never overwrite it with a hand-written claim" in CORE
    assert "never re-run `init` over it" in CORE
    assert "template route: ... is stronger" in CORE
    assert "Action, not advice" in CORE


def test_precheck_stage_next_driven_interrogate_blocker():
    assert "Lint + interrogate = one pre-check stage" in CORE
    assert "Prove: one command, tool owns the verdict" in CORE
    assert "Typed PASS/DONE is not a verdict" in CORE
    assert ("One command per block: never batch "
            "lint/interrogate/check") in CORE
    assert "STOP on FAIL/warn" in CORE
    assert "INTERROGATE FAIL/warn = BLOCKER like check FAIL" in CORE
    assert "no DONE until strengthened + interrogate clean" in CORE
    assert "Baseline FAIL is worse" in CORE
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
    assert "`--min-strength 80` always on the final check" in CORE
    assert "gate 80 default" in CORE
    assert "same checks, strength, verdict" in CORE
    assert "Strength under 50 = weak proof" in CORE
    assert "Never accept silently" in CORE


def test_no_done_before_receipt_unchanged():
    assert "Never claim a task is done, fixed, built, or working" in CORE
    assert "No receipt = not complete" in CORE
    assert ("delivery wording comes only after reading the PASS "
            "receipt") in CORE
    assert "Manual verification never substitutes" in CORE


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
    assert "even if task/claim never says so" in CORE
    assert "read-only, never overwrite" in CORE
    assert "showproof lock-inputs <inputs>" in CORE
    assert "SHOWPROOF_INPUT_LOCK" in CORE
    assert "Pin each by `sha256`" in CORE
    assert "sample totals counted from it" in CORE
    assert "never invented" in CORE
    assert "report numbers via `consistent_values`" in CORE
    assert "Every named deliverable gets a check" in CORE
    assert "unchecked = not proven" in CORE
