"""Round-3 skill cost/readability pins (Dec 22).

SKILL.md is plain numbered steps, one rule per bullet. Round-3
concepts are plain words, no invented flags: lock-inputs, requirements map + PARTIAL, one-command prove,
light red/green vs pre-fix. Cost cuts: max 2
recipes, retry caps, <3x aim. Hard rules unchanged: strength 80
full, interrogate blocker, no DONE before receipt, sticky
invocation, fake secrets split-assembled.

Run: pytest tests/test_skill_cost_r3_dec22.py
"""
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _core():
    with open(os.path.join(ROOT, "skills/showproof/SKILL.md"),
              encoding="utf-8") as fh:
        return fh.read()


CORE = _core()
FLAT = re.sub(r"\s+", " ", CORE)
# Claude4 cut: edge phrases live in recipes; rules must survive
# somewhere in core+recipes (checklist in test_skill_cut_claude4).
import glob as _glob
ALL = FLAT + " " + " ".join(
    re.sub(r"\s+", " ", open(p, encoding="utf-8").read())
    for p in sorted(_glob.glob(os.path.join(
        ROOT, "skills/showproof/recipes/*.md"))))


def test_core_shrank_under_old_ratchet():
    assert len(CORE.encode()) == 4639
    assert len(CORE.encode()) <= 9000


def test_round3_concepts_plain_words():
    assert "Map the work" in FLAT
    assert "Lock the inputs" in CORE
    assert "Pin inputs and test files by `sha256`" in FLAT
    assert "Prove with one command" in CORE
    assert "red/green" in ALL
    assert "green summary" in ALL
    # Exact real subcommands for the concepts (r3 merge).
    assert "showproof prove claim.json --bundle evidence/" in FLAT
    assert "showproof lock-inputs <inputs>" in FLAT
    assert "SHOWPROOF_INPUT_LOCK" in ALL
    assert "PARTIAL is not done" in FLAT
    assert "not_proven" in FLAT
    assert "pre-fix git version" in ALL
    assert "--lock" not in FLAT
    assert "--map" not in FLAT


def test_cost_caps():
    assert "under 3x" in FLAT
    assert "max 2" in FLAT  # recipes per task
    assert "3 prove runs total" in FLAT
    assert "3 prove runs total" in FLAT
    assert "Light-to-full resets" in ALL
    assert "max 2 each" in FLAT
    assert "max 2 each" in FLAT
    assert "Same failure twice" in FLAT
    assert "report FAIL, not done" in FLAT


def test_hard_rules_kept():
    assert "gate 80" in FLAT
    assert "Interrogate FAIL" in FLAT
    assert "No receipt = not done" in FLAT
    assert "every command; never mix" in FLAT
    assert "split-assembled at runtime" in ALL
    assert "gate 50" in ALL  # light stays labelled, not full


def test_numbered_steps_present():
    for n in range(1, 8):
        assert f"\n{n}. **" in CORE, n


def test_r3_review_fixes():
    # Headings consistent: every step is a ## heading.
    for n in range(1, 8):
        assert f"\n{n}. **" in CORE
    # Order: map list before init, recipe before fill.
    assert CORE.index("Map the work") < CORE.index("init claim.json")
    assert CORE.index("Read one recipe") < \
        CORE.index("Write `claim.json` last")
    assert "before writing the claim" in FLAT
    # Recipe cap exemption + cost aim never overrides.
    assert "cap-exempt" in FLAT
    assert "cost never overrides" in FLAT
    # Never re-run unchanged; sticky pytest; Windows mkdir.
    assert "never re-run an unchanged command" in FLAT
    assert "pytest --version" in ALL
    assert "New-Item -ItemType Directory -Force" in ALL
    # Warn-cap + moderate defined plainly/coherently.
    assert "Warn-cap:" in ALL
    assert "never lower after FAIL" in ALL
    # Restored: planned != run, FAIL receipt, majority shapes.
    assert "Planned is not run" in FLAT
    assert "Receipt: FAIL (4/6)" in CORE
    assert "Majority shapes:" in ALL
