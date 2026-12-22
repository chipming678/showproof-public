"""Sequence fix (Dec 22 r3-12): inspect+lock first, checks last.

Benefit-campaign failure shape: deliverable+claim written in the
first turn, seed invented/overwritten, checks reverse-engineered
from output, one check covering several requirements, numbers
copied from the deliverable. Pins: skill Step 1 is inspect +
lock-inputs with no deliverable/claim writes that same turn and
never writing seed; claim checks are filled only after the
deliverable runs and its output is read; code/document/data
templates and recipes carry input_lock + consistent_values +
requirements slots, one requirement per check plus an anchor.

Run: pytest tests/test_sequence_dec22_12.py
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim
from showproof.templates import get_template

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


CORE = _read("skills/showproof/SKILL.md")
FLAT = re.sub(r"\s+", " ", CORE)


def test_skill_size_plain_numbered():
    assert len(CORE.encode()) <= 9000
    for n in range(10):
        assert f"## Step {n}." in CORE


def test_step1_inspect_lock_first_turn_no_writes():
    step1 = CORE.index("## Step 1.")
    step2 = CORE.index("## Step 2.")
    body = FLAT[FLAT.index("Step 1."):FLAT.index("Step 2.")]
    assert step1 < step2
    assert "First turn = inspect only" in body
    assert "No deliverable/claim/template writes that same turn" in body
    assert "Never write/create seed files" in body
    assert "missing = stop" in body
    assert "showproof lock-inputs <inputs>" in body
    assert "Before other work" in body
    # Locking precedes mapping, recipe, template and prove.
    assert CORE.index("lock-inputs") < CORE.index("Step 3. Map")
    assert CORE.index("lock-inputs") < CORE.index("init claim.json")
    assert CORE.index("lock-inputs") < CORE.index("showproof prove")


def test_claim_checks_after_deliverable_runs_output_read():
    assert "Build, run, read output/files first; only then fill" in FLAT
    assert "output read, never guessed" in FLAT
    assert "never re-lock after work" in FLAT
    # Fill instruction sits in Step 6, after template route.
    assert CORE.index("Route to a template") < \
        CORE.index("only then fill")


def test_one_check_per_requirement_plus_anchor():
    assert "one check per requirement = requirements map" in FLAT
    assert "never map two requirements to one check" in FLAT
    assert "Every requirement: its one check + anchor check" in FLAT
    assert "Anchor = independent evidence, not deliverable echo" in FLAT


def test_templates_carry_sequence_slots():
    for name in ("code", "document", "data"):
        template = get_template(name)
        parse_claim(template, source=name)  # schema-valid slot shapes
        lock = template["input_lock"]
        assert lock["manifest_env"] == "SHOWPROOF_INPUT_LOCK"
        assert lock["manifest_sha256"] == "0" * 64  # fails until filled
        assert lock["inputs"] == ["REPLACE_ME_INPUT"]
        # consistent_values slot on a document check, value slot 0.
        docs = [c for c in template["checks"]
                if c["type"] == "document"
                and c.get("consistent_values")]
        assert len(docs) == 1, name
        entry = docs[0]["consistent_values"][0]
        assert entry["label"] == "REPLACE_ME_LABEL"
        assert entry["value"] == 0
        assert entry["files"]
        # One requirement per non-OPT-IN check, mapped 1:1.
        mapped = [c["name"] for c in template["checks"]
                  if not c["name"].startswith("OPT-IN")]
        assert len(template["requirements"]) == len(mapped), name
        assert [m["checks"] for m in template["requirement_map"]] == \
            [[n] for n in mapped], name
        assert all("REPLACE_ME_REQUIREMENT_" in r["text"]
                   for r in template["requirements"]), name
        # Anchor: a command check that re-reads/runs, not an echo.
        commands = [c for c in template["checks"]
                    if c["type"] == "command"]
        assert commands, name
    # Document anchor recounts from the locked input explicitly.
    doc_cmds = [c for c in get_template("document")["checks"]
                if c["type"] == "command"]
    assert any("anchor recount from locked input" in c["name"]
               for c in doc_cmds)


def test_other_templates_unchanged_shape():
    for name in ("video", "web", "api"):
        template = get_template(name)
        assert "input_lock" not in template, name
        assert "requirements" not in template, name


def test_recipes_carry_sequence_and_slots():
    for rel in ("skills/showproof/recipes/document.md",
                "skills/showproof/recipes/code.md"):
        text = _read(rel)
        flat = re.sub(r"\s+", " ", text)
        assert "inspect + lock inputs first turn" in flat, rel
        assert "no deliverable/claim writes that same turn" in flat, rel
        assert "never write seed" in flat, rel
        assert "read output, then fill checks" in flat, rel
        assert "one check per requirement + anchor" in flat, rel
        for slot in ('"input_lock"', '"requirements"',
                     '"requirement_map"', '"consistent_values"'):
            assert slot in text, (rel, slot)
    # document.md carries both document and data examples with slots.
    doc = _read("skills/showproof/recipes/document.md")
    assert doc.count('"input_lock"') >= 2
    assert doc.count('"consistent_values"') >= 2


def test_recipe_examples_with_slots_parse():
    for rel in ("skills/showproof/recipes/document.md",
                "skills/showproof/recipes/code.md"):
        for block in re.findall(r"```json\n(.*?)```",
                                _read(rel), re.S):
            data = json.loads(block)
            if isinstance(data, dict) and "checks" in data:
                parse_claim(data, source=rel)
