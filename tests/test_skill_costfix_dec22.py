"""Costfix skill pins (Dec 22, r3/dec22-9-costfix).

Harness-neutral cost order: build first, prove last; exactly one
recipe; recipe claim example as skeleton (skip doctor/init when it
covers the map); hard stop caps. Core must not grow past the
pre-costfix 8898 bytes; r3 merge with sequence/anchor
pins core at 8997 (<=9000). Hard rules unchanged.

Run: pytest tests/test_skill_costfix_dec22.py
"""
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
with open(os.path.join(ROOT, "skills/showproof/SKILL.md"),
          encoding="utf-8") as fh:
    CORE = fh.read()
FLAT = re.sub(r"\s+", " ", CORE)


def test_core_did_not_grow():
    assert len(CORE.encode()) == 4639
    assert len(CORE.encode()) <= 9000


def test_build_first_prove_last():
    assert "Build first" in CORE
    assert "prove last" in FLAT
    assert "never reverse-engineered" in FLAT
    # Ceremony is after deliverables, not pre-deliverables.
    assert "pre-deliverables" not in CORE
    assert "Map the work" in CORE
    # Map still precedes claim filling (spec-first preserved).
    assert CORE.index("Map the work") < CORE.index("Write `claim.json` last")


def test_one_recipe_and_skeleton():
    assert "Exactly one task recipe" in CORE
    assert "Exactly one task recipe" in CORE
    assert "Copy the recipe example" in CORE
    assert "only when tools are uncertain" in FLAT
    assert "Never batch separate lint/interrogate/check" in FLAT


def test_stop_caps_and_hard_rules():
    assert "3 prove runs total" in FLAT
    assert "report FAIL, not done" in FLAT
    assert "Same failure twice" in FLAT
    assert "No receipt = not done" in FLAT
    assert "gate 80" in FLAT
    assert "Interrogate FAIL" in FLAT
