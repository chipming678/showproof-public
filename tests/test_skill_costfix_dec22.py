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
    assert len(CORE.encode()) == 8997
    assert len(CORE.encode()) <= 9000


def test_build_first_prove_last():
    assert "Build first, prove last" in CORE
    assert "No doctor/init/lint/interrogate/prove until work exists" in FLAT
    assert "claim from map, never reverse-engineered" in FLAT
    # Ceremony is after deliverables, not pre-deliverables.
    assert "pre-deliverables" not in CORE
    assert "Init after map+deliverables" in CORE
    # Map still precedes claim filling (spec-first preserved).
    assert CORE.index("Step 3. Map") < CORE.index("Step 6. Claim skeleton")


def test_one_recipe_and_skeleton():
    assert "Exactly 1 task recipe" in CORE
    assert "Exactly one task recipe" in CORE
    assert "Recipe claim example = skeleton" in CORE
    assert "Covers every map line? Skip doctor/init" in FLAT
    assert "Prove alone replaces separate lint+interrogate+check runs" in FLAT


def test_stop_caps_and_hard_rules():
    assert "3 prove runs total" in FLAT
    assert "At cap: report FAIL, no loop" in FLAT
    assert "Same failure twice = stop/change" in FLAT
    assert "No receipt = not complete" in FLAT
    assert "--min-strength 80" in FLAT
    assert "INTERROGATE FAIL/warn = BLOCKER" in FLAT
