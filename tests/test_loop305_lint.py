"""Loop 305: lint/strength honesty, command-tail round.

Measured before -> after (min_tests_passed=20 beside each;
honest counterparts pinned beside each hole):

- Backgrounding masked nothing: `pytest &`, `pytest & wait`,
  `& disown`, `& jobs`, `; wait` all scored command 20 with
  no lint warning, though the shell exits 0 without the
  suite's verdict (a bare `wait` exits 0 whatever the job
  did). Now masked (6) and lint-named. `wait $!` / `wait %1`
  / `wait -n` return the job's status and keep 20.
- A pipe into a pass-through filter masked nothing:
  `pytest | wc -l` / `| sort` / `| tr` / `| sed -n 1p` /
  `| awk '{print}'` / `|& wc -l` scored 20. Now masked (6),
  like `| cat`. Asserting tails keep 20: `| grep passed`,
  `| jq -e .ok`, awk with an END exit, and any pipe under
  `set -o pipefail`.
- Constant shell tests scored unknown (8, 13 with a test
  count) and unmasked a tail (`pytest; test 1 = 1` = 20):
  `test 1 = 1`, `test 2 -gt 1`, `[[ abc == abc ]]`,
  `(( 1 ))`, `let x=1`. Now trivial (1); as a tail, masked.
  A variable comparison still asserts (unknown).
- `! pytest` scored 13 with no lint/explain naming: the
  negation was an unnamed deduction and the test-count
  bonus still paid on a failure report. Now 8, named in
  lint and explain, no test-count bonus. `! ! pytest`
  scored 13 too; now the honest 20. `pytest && ! grep -q
  error log` (absence beside a real run) keeps 20/unwarned.
"""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import Claim
from showproof.explain import explain_claim, lint_claim
from showproof.strength import command_assessment, proof_strength


def _assess(command, **kw):
    return command_assessment(
        {"type": "command", "command": command,
         "min_tests_passed": 20, **kw})


def _lint(command):
    checks = [{"type": "command", "command": command,
               "min_tests_passed": 20}]
    claim = Claim(task="do the thing", checks=copy.deepcopy(checks),
                  max_age_seconds=3600)
    return " | ".join(w["message"] for w in lint_claim(claim))


@pytest.mark.parametrize("command", [
    "pytest -q &",
    "pytest -q & wait",
    "pytest -q; wait",
    "pytest -q & disown",
    "pytest -q & jobs",
    "bash -c 'pytest -q & wait'",
    "pytest -q; test 1 = 1",
    "pytest -q | wc -l",
    "pytest -q | sort",
    "pytest -q | uniq",
    "pytest -q | tr a b",
    "pytest -q | cut -c1-80",
    "pytest -q | rev",
    "pytest -q | tac",
    "pytest -q | nl",
    "pytest -q | fold",
    "pytest -q | column -t",
    "pytest -q | paste -sd,",
    "pytest -q | sed -n 1p",
    "pytest -q | awk '{print}'",
    "pytest -q |& wc -l",
    "pytest -q | tee log.txt | wc -l",
])
def test_masking_tails_score_masked_and_named(command):
    assessed = _assess(command)
    assert assessed["masked"] is True, command
    assert assessed["points"] == 6, command
    assert "command failure is masked" in _lint(command), command


@pytest.mark.parametrize("command", [
    "pytest -q",
    "pytest -q & wait $!",
    "pytest -q & wait %1",
    "pytest -q & wait -n",
    "pytest -q | grep passed",
    "pytest -q | jq -e .ok",
    "pytest -q | awk '/passed/{f=1} END{exit !f}'",
    "set -o pipefail; pytest -q | wc -l",
    "pytest -q && ! grep -q error log.txt",
    "! ! pytest -q",
])
def test_honest_tails_keep_full_credit(command):
    assessed = _assess(command)
    assert assessed["masked"] is False, command
    assert assessed["points"] == 20, command
    assert "masked" not in _lint(command), command
    assert "negated" not in _lint(command), command


@pytest.mark.parametrize("command", [
    "test 1 = 1",
    "test 2 -gt 1",
    "test abc = abc",
    "[[ abc == abc ]]",
    "(( 1 ))",
    "let x=1",
    "wait",
    "jobs",
    "disown",
])
def test_constant_commands_are_trivial(command):
    assessed = command_assessment(
        {"type": "command", "command": command})
    assert assessed["trivial"] is True, command
    assert assessed["points"] == 1, command


def test_variable_comparison_still_asserts():
    assessed = command_assessment(
        {"type": "command", "command": 'test "$x" = "$y"'})
    assert assessed["trivial"] is False
    assert assessed["points"] == 8


def test_negated_runner_named_and_no_test_bonus():
    assessed = _assess("! pytest -q")
    assert assessed["negated"] is True
    assert assessed["points"] == 8
    assert "command is negated" in _lint("! pytest -q")
    checks = [{"type": "command", "command": "! pytest -q",
               "min_tests_passed": 20}]
    explained = explain_claim(Claim(
        task="t", checks=copy.deepcopy(checks), max_age_seconds=3600))
    assert "negated" in " ".join(explained["checks"][0]["could_fail"])
    # Score-level: negated suite is weaker than the honest one.
    honest = proof_strength({"task": "t", "max_age_seconds": 3600,
                             "checks": [{"type": "command",
                                         "command": "pytest -q",
                                         "min_tests_passed": 20}]})
    negated = proof_strength({"task": "t", "max_age_seconds": 3600,
                              "checks": checks})
    assert honest["score"] == 42
    assert negated["score"] < honest["score"]
