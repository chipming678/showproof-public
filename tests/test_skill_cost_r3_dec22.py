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


def test_core_shrank_under_old_ratchet():
    assert len(CORE.encode()) == 8997
    assert len(CORE.encode()) <= 9000


def test_round3_concepts_plain_words():
    assert "requirements map" in FLAT
    assert "Lock the inputs" in CORE
    assert "Pin each by `sha256`" in FLAT
    assert "Prove: one command" in CORE
    assert "Red (FAIL)?" in FLAT
    assert "Green (PASS)?" in FLAT
    # Exact real subcommands for the concepts (r3 merge).
    assert "showproof prove claim.json --bundle evidence/" in FLAT
    assert "showproof lock-inputs <inputs>" in FLAT
    assert "SHOWPROOF_INPUT_LOCK" in FLAT
    assert "PARTIAL != done" in FLAT
    assert "not_proven" in FLAT
    assert "red/green vs pre-fix" in FLAT
    assert "--lock" not in FLAT
    assert "--map" not in FLAT


def test_cost_caps():
    assert "<3x" in FLAT
    assert "Max 2" in FLAT  # recipes per task
    assert "3 prove runs total" in FLAT
    assert "totals per prove, not per check" in FLAT
    assert "Light→full resets once" in FLAT
    assert "2 lint passes" in FLAT
    assert "2 interrogate strengthen passes" in FLAT
    assert "Same failure twice" in FLAT
    assert "report FAIL, no loop" in FLAT


def test_hard_rules_kept():
    assert "--min-strength 80" in FLAT
    assert "INTERROGATE FAIL/warn = BLOCKER" in FLAT
    assert "No receipt = not complete" in FLAT
    assert "for EVERY command; never mix" in FLAT
    assert "fake secrets split-assembled at runtime" in FLAT
    assert "gate 50" in FLAT  # light stays labelled, not full


def test_numbered_steps_present():
    for step in ("Step 0.", "Step 1.", "Step 2.", "Step 3.",
                 "Step 4.", "Step 5.", "Step 6.", "Step 7.",
                 "Step 8.", "Step 9."):
        assert step in CORE, step


def test_r3_review_fixes():
    # Headings consistent: every step is a ## heading.
    for n in range(10):
        assert f"## Step {n}." in CORE
    # Order: map list before init, recipe before fill.
    assert CORE.index("Step 3. Map") < CORE.index("init claim.json")
    assert CORE.index("Step 5. Read one recipe") < \
        CORE.index("Pure-fill:")
    assert "BEFORE init" in FLAT and "BEFORE filling" in FLAT
    # Recipe cap exemption + cost aim never overrides.
    assert "cap-exempt (setup/recovery)" in FLAT
    assert "never overrides hard rules" in FLAT
    # Never re-run unchanged; sticky pytest; Windows mkdir.
    assert "Never re-run an unchanged command" in FLAT
    assert "<sticky-python> -m pytest --version" in FLAT
    assert "New-Item -ItemType Directory -Force" in FLAT
    # Warn-cap + moderate defined plainly/coherently.
    assert "Warn-cap plain:" in FLAT
    assert "never lower gate after FAIL" in FLAT
    # Restored: planned != run, FAIL receipt, majority shapes.
    assert "Planned ≠ run" in FLAT
    assert "Receipt: FAIL (4/6)" in CORE
    assert "Majority shapes:" in FLAT
