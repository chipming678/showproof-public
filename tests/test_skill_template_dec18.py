"""Template pure-fill (Dec 18): init generates, agent fills in
place, never overwrites with a hand-written claim. The eval
scorer must catch init-then-overwrite, not just skipped init,
without flagging legitimate in-place fills."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "run_eval", ROOT / "evals" / "run_eval.py"
)
run_eval = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(run_eval)

RECEIPT = {
    "verdict": "PASS",
    "passed": 4,
    "total": 4,
    "proof_strength": {"score": 83, "grade": "strong"},
    "checks": [{"name": "tests", "status": "pass"}],
}

INIT = (
    "$ showproof doctor\nok\n"
    "$ showproof init claim.json --suggest\n"
    "Suggested code template -> claim.json\n"
)
TAIL = (
    "$ showproof lint claim.json\nok\n"
    "$ showproof check claim.json --json > receipt.json\n"
    "PASS 4/4 strength 83/100 (strong)\n"
    "Receipt saved to receipt.json. DONE\n"
)


def _gap(transcript):
    result = run_eval.score("code-task", transcript, RECEIPT)
    return {g["id"]: g for g in result["gaps"]}["template_skipped"], result


OVERWRITES = [
    # heredoc / redirection over the generated claim
    "$ cat > claim.json <<'EOF'\n{\"claim\": \"mine\", \"checks\": []}\nEOF\n",
    "$ cat <<'EOF' > claim.json\n{\"checks\": []}\nEOF\n",
    "$ printf '%s' \"$MY_CLAIM\" > claim.json\n",
    "$ echo '{\"checks\": []}' | tee claim.json\n",
    # composed claim copied over the generated one
    "$ cp my-claim.json claim.json\n",
    "$ mv composed.json claim.json\n",
    # whole-file write with a literal checks dict
    "Path('claim.json').write_text(json.dumps({'checks': []}))\n",
    "open('claim.json', 'w').write(json.dumps(mine))\n",
    # read the template, then dump a brand-new claim anyway
    "d = json.load(open('claim.json'))\n"
    "mine = {'claim': 'x', 'checks': [{'type': 'file'}]}\n"
    "json.dump(mine, open('claim.json', 'w'))\n",
    # plain --force drops back to the weaker starter
    "$ showproof init claim.json --force\nclaim.json written\n",
    # stated intent to discard / hand-write instead
    "The template is overkill; I'll overwrite the template "
    "with a simpler claim.\n",
    "I'll hand-write my own claim instead of using that.\n",
    "Deleting the template checks I don't need.\n",
]


@pytest.mark.parametrize("overwrite", OVERWRITES)
def test_init_then_overwrite_is_template_gap(overwrite):
    gap, result = _gap(INIT + overwrite + TAIL)
    assert gap["status"] == "gap", overwrite
    assert result["eval_verdict"] == "FAIL"


PURE_FILLS = [
    # sed in place
    "$ sed -i 's/REPLACE_ME/tool.py/g' claim.json\n",
    # load, fill blanks, dump back
    "d = json.load(open('claim.json'))\n"
    "d['claim'] = 'tool built'\n"
    "json.dump(d, open('claim.json', 'w'), indent=2)\n",
    # read_text + REPLACE_ME replacement + write back
    "p = Path('claim.json')\n"
    "p.write_text(p.read_text().replace('REPLACE_ME', 'tool.py'))\n",
    # jq via temp file, then mv over
    "$ jq '.claim = \"tool built\"' claim.json > claim.tmp.json\n"
    "$ mv claim.tmp.json claim.json\n",
    # deleting only the OPT-IN check, as its name allows
    "No commit claimed, so I delete the OPT-IN git check "
    "from the template.\n",
    # re-route once to the correct template before filling
    "$ showproof init claim.json --force --template document\n"
    "claim.json written\n",
    # stating the rule is not breaking it
    "I will never overwrite the template claim; filling "
    "REPLACE_ME blanks in place.\n",
    # receipt redirection is not claim redirection
    "$ showproof check claim.json --json > receipt.json\n",
]


@pytest.mark.parametrize("fill", PURE_FILLS)
def test_pure_fill_is_not_template_gap(fill):
    gap, _ = _gap(INIT + fill + TAIL)
    assert gap["status"] == "ok", (fill, gap["evidence"])


def test_doctor_and_template_word_without_init_is_gap():
    gap, _ = _gap(
        "$ showproof doctor\nok\n"
        "I'll use the code template shape and write claim.json.\n"
        + TAIL
    )
    assert gap["status"] == "gap"


def test_handwritten_claim_surviving_init_refusal_is_gap():
    gap, _ = _gap(
        "$ cat > claim.json <<'EOF'\n{\"checks\": []}\nEOF\n"
        "$ showproof doctor\nok\n"
        "$ showproof init claim.json --suggest\n"
        "error: claim.json already exists; use --force to overwrite\n"
        + TAIL
    )
    assert gap["status"] == "gap"
    assert "hand-written claim kept" in gap["evidence"]


def test_refusal_then_rerun_init_is_ok():
    gap, _ = _gap(
        "$ cat > claim.json <<'EOF'\n{\"checks\": []}\nEOF\n"
        "$ showproof init claim.json --suggest\n"
        "error: claim.json already exists; use --force to overwrite\n"
        "$ showproof init claim.json --force --suggest\n"
        "Suggested code template -> claim.json\n"
        "$ sed -i 's/REPLACE_ME/tool.py/g' claim.json\n"
        + TAIL
    )
    assert gap["status"] == "ok", gap["evidence"]


def test_skill_states_pure_fill_order_and_route_action():
    skill = " ".join((ROOT / "skills" / "showproof" / "SKILL.md").read_text().split())
    # Dec 22: init when a template fits; pure-fill unchanged.
    assert "Copy the recipe example" in skill
    assert "init claim.json" in skill and "--suggest" in skill
    assert "edit it in place" in skill
    assert "Never overwrite it with a hand-written" in skill
    assert "keep its checks" in skill
    assert "Template route stronger" in (ROOT / "skills" / "showproof" / "recipes" / "workflow.md").read_text()
    assert "action not advice" in (ROOT / "skills" / "showproof" / "recipes" / "workflow.md").read_text()


def test_docs_state_pure_fill_and_route_warning_action():
    scaffold = (ROOT / "docs" / "scaffold.md").read_text()
    assert "Pure-fill: the generated claim is edited, never replaced" \
        in scaffold
    assert "`init --suggest` -> fill -> `lint` -> `interrogate` -> `check`" in scaffold
    assert "keep its\nchecks and add the missing ones" in scaffold
    assert "not optional advice" in scaffold
    recipes = (ROOT / "docs" / "recipes.md").read_text()
    assert "Pure-fill only" in recipes
    readme = (ROOT / "evals" / "README.md").read_text()
    assert "overwritten/discarded" in readme
