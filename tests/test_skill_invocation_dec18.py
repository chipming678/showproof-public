"""Skill invocation/order pins (Dec 18 blind-test gaps).

A blind agent given only SKILL.md drifted back to bare ``showproof``
for later commands, linted before the work files existed, and had
no explicit working directory. These pins keep the fixes in the
core skill and the workflow/commands recipes: one chosen invocation
for every command, mkdir/cd first, init claim edited in place, and
create -> lint -> interrogate -> check order.
"""
import os
import re

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return re.sub(r"\s+", " ", fh.read())


CORE = _read("skills/showproof/SKILL.md")
WORKFLOW = _read("skills/showproof/recipes/workflow.md")
COMMANDS = _read("skills/showproof/recipes/commands.md")


def test_core_invocation_picked_once_for_every_command():
    # Dec 22 readability rewrite wording; same pins.
    assert "Use it, env prefix included, for EVERY command" in CORE
    assert "Bare `showproof` is a placeholder" in CORE
    assert "Pick one exact form" in CORE
    assert "Never mix forms" in CORE
    # Fallback that works becomes the invocation, final check too.
    assert "First form that works stays chosen for every later " \
        "command, check included" in CORE
    assert "Bare `showproof` not given? Never use it" in CORE


def test_recipes_repeat_chosen_invocation_placeholder():
    for text in (WORKFLOW, COMMANDS):
        assert "placeholder for the one chosen invocation" in text
        assert "never mix in bare `showproof`" in text
        assert "`python3 -m showproof`" in text
    # commands.md names its own commands as covered, not just check.
    assert "verify-dir, watch, badge, completions included" in COMMANDS
    # workflow install path becomes the invocation, no bare relapse.
    assert "that path is then the chosen invocation for every " \
        "later command" in WORKFLOW
    assert "Confirm with that same invocation" in WORKFLOW


def test_explicit_mkdir_cd_working_directory():
    for text in (CORE, WORKFLOW, COMMANDS):
        assert "mkdir -p <workdir> && cd <workdir>" in text
    assert "Set workdir first, stay in it" in CORE
    assert "run every command from it" in WORKFLOW


def test_init_claim_edited_in_place_never_overwritten():
    assert "Edit in place:" in CORE
    assert "never overwrite it with a hand-written claim" in CORE
    assert "never re-run `init` over it" in CORE
    assert "claim exists: edit it" in CORE
    assert "Edit the init-generated `claim.json` in place: never " \
        "overwrite it" in WORKFLOW
    assert "`--force` discards your edits" in WORKFLOW
    assert 'take that refusal as "edit the existing claim in ' \
        'place"' in WORKFLOW


def test_create_before_lint_order_everywhere():
    assert "create -> lint -> interrogate -> check" in \
        WORKFLOW.lower()
    # Dec 22 lighter route: doctor/init conditional, but
    # lint -> interrogate -> check order is unchanged.
    assert "Doctor only when it can change something" in CORE
    assert "Template fits" in CORE
    assert "Lint + interrogate = one pre-check stage" in CORE
    assert "Follow each `next:`" in CORE
    assert "never lint a claim pointing at files that do not " \
        "exist yet" in WORKFLOW
    assert "Bounds from real files" in CORE


def test_command_sequence_lint_interrogate_check_in_order():
    for text in (CORE, WORKFLOW):
        lint = text.index("showproof lint claim.json")
        interrogate = text.index("showproof interrogate claim.json")
        check = text.index("showproof check claim.json --min-strength 80 --bundle")
        assert lint < interrogate < check
