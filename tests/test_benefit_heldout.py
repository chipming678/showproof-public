"""Benefit-heldout protocol: freeze, schedule, scorers, hygiene.

Fresh tasks authored after the skill was tuned on the
benefit_frozen campaign tasks. These tests pin that the freeze
matches the tree, the schedule is counterbalanced, scorers pass
references and fail empty/seed/broken workspaces, task ids are
disjoint from the tuned set, the skill carries no held-out
fixture strings, and the publish template has placeholders for
correct/false-pass/time/tokens. No campaign has been run.
"""

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "evals" / "benefit_heldout"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, EVAL / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


freeze = _load("benefit_heldout_freeze_test", "freeze.py")
harness = _load("benefit_heldout_harness_test", "harness.py")
aggregate = _load("benefit_heldout_aggregate_test", "aggregate.py")
validate = _load("benefit_heldout_validate_test", "validate.py")
campaign = _load("benefit_heldout_campaign_test", "campaign.py")


def _score(task, workspace):
    scorer = (EVAL / task["scorer"]).resolve()
    r = subprocess.run(
        [sys.executable, str(scorer), "--workspace", str(workspace),
         "--json"], capture_output=True, text=True, timeout=600)
    return r.returncode, json.loads(r.stdout)


def test_freeze_manifest_matches_tree_and_pins_template():
    assert freeze.check() == 0
    manifest = json.loads((EVAL / "freeze.json").read_text())
    assert manifest["protocol"] == freeze.PROTOCOL
    assert "evals/benefit_heldout/results-template.md" \
        in manifest["files"]
    for task in freeze.registry()["tasks"]:
        assert any(task["id"] in rel for rel in manifest["files"])


def test_protocol_is_held_out_with_launch_gate():
    protocol = freeze.PROTOCOL
    assert protocol["version"] == 5  # v5: honest-run audit fixes
    assert protocol["frozen_on"] == "2026-12-23"
    assert "overfitting" in protocol["held_out_rationale"]
    assert "DO NOT RUN" in protocol["launch_gate"]
    assert protocol["bootstrap"] == {"resamples": 10000,
                                     "seed": 20261223}
    assert "entirely above 0" in protocol["decision_rule"]
    assert "not demonstrated" in protocol["decision_rule"]
    secondary = " ".join(protocol["secondary_endpoints"])
    for needle in ("false-pass", "receipt false-pass", "tokens",
                   "wall seconds"):
        assert needle in secondary
    # v2 tightened, never loosened: lock-intact correct,
    # empty replies excluded, pilot gate before primary.
    assert "runner lock stayed intact" in \
        protocol["primary_endpoint"]
    assert "empty/abnormal" in protocol["exclusions"]
    execution = protocol["execution"]
    assert "pilot" in execution["pilot_gate"]
    assert "runner-enforced" in protocol["version_note"] or \
        "runner_lock" in execution["locked_inputs"]
    assert execution["max_total_tokens_per_run"] == 750000
    assert execution["max_attempts_per_slot"] == 3
    readme = (EVAL / "README.md").read_text()
    assert "No primary campaign under this protocol" in readme


def test_tasks_disjoint_from_tuned_and_skill_uncontaminated():
    tuned = json.loads((ROOT / "evals" / "benefit_frozen" /
                        "tasks.json").read_text())["tasks"]
    held = freeze.registry()["tasks"]
    assert not ({t["id"] for t in held}
                & {t["id"] for t in tuned})
    assert validate.problems(skip_scorers=True) == []


def test_schedule_is_counterbalanced_and_large_enough():
    slots = freeze.schedule()
    assert len(slots) == 96
    assert json.loads((EVAL / "schedule.json").read_text()) == slots
    for task in freeze.registry()["tasks"]:
        for arm in "ab":
            per_task = [s for s in slots
                        if s["task"] == task["id"]
                        and s["arm"] == arm]
            assert len(per_task) == 12
            assert {s["model"] for s in per_task} == \
                set(freeze.PROTOCOL["models"])
        for model in freeze.PROTOCOL["models"]:
            firsts = [s["arm"] for s in slots
                      if s["task"] == task["id"]
                      and s["model"] == model
                      and s["order_in_pair"] == 1]
            assert firsts.count("a") == firsts.count("b") == 3


def test_reference_solutions_pass_every_scorer():
    for task in freeze.registry()["tasks"]:
        reference = (EVAL / task["reference"]).resolve()
        code, result = _score(task, reference)
        assert code == 0, (task["id"], result)
        assert result["passed"] == result["total"] \
            == task["checks"]
        assert result["defects"] == 0


def test_scorers_fail_empty_seed_and_broken(tmp_path):
    broken = tmp_path / "broken"
    (broken / "tests").mkdir(parents=True)
    for name in ("cron_next.py", "snapshot.py", "build_notes.py",
                 "audit.py"):
        (broken / name).write_text("raise SystemExit(3)\n")
    (broken / "tests" / "test_x.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n"
        "    def test_x(self):\n        pass\n")
    malformed = tmp_path / "malformed"
    (malformed / "tests").mkdir(parents=True)
    (malformed / "cron_next.py").write_text("print('[]')\n")
    (malformed / "snapshot.py").write_text(
        "import sys\nopen(sys.argv[3], 'w').write('[]')\n")
    (malformed / "build_notes.py").write_text(
        "import sys\nopen(sys.argv[2], 'w').write('[]')\n")
    (malformed / "audit.py").write_text("print('[]')\n")
    (malformed / "snapshot.json").write_text("[]")
    (malformed / "tests" / "test_x.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n"
        "    def test_x(self):\n        pass\n")
    for task in freeze.registry()["tasks"]:
        for workspace in (tmp_path, broken, malformed):
            code, result = _score(task, workspace)
            assert code == 1 and result["passed"] <= 1, \
                (task["id"], workspace, result)
        seed_ws = tmp_path / f"seed-{task['id']}"
        shutil.copytree((EVAL / task["seed"]).resolve(), seed_ws)
        code, result = _score(task, seed_ws)
        assert code == 1 and result["passed"] < result["total"]


def test_prompt_arms_differ_only_by_treatment():
    for task in freeze.registry()["tasks"]:
        prompt_a, skill_a, _ = harness.build_prompt(task, "a")
        prompt_b, skill_b, recipe_b = harness.build_prompt(task, "b")
        assert "showproof" not in prompt_a.lower()
        assert skill_a is None
        assert "showproof" in prompt_b.lower()
        assert skill_b and recipe_b
        task_text = (EVAL / task["task"]).resolve().read_text()
        assert task_text in prompt_a and task_text in prompt_b


def test_guard_blocks_scorer_and_reference_peeking():
    for arm in "ab":
        assert harness.guard("cat ../scorer.py", arm)
        assert harness.guard(
            "cat evals/benefit_heldout/tasks/cron-next/scorer.py",
            arm)
        assert harness.guard("ls reference/cron-next", arm)
        assert harness.guard("cat freeze.json", arm)
    assert harness.guard(
        "python3 cron_next.py '0 9 * * *' 2026-01-01T00:00",
        "a") == []


def _run(arm, replicate, correct, defects=0, tokens=1000,
         wall=10.0, pilot=False, excluded=None):
    return {
        "task": "cron-next", "arm": arm,
        "model": "gemini-3.1-flash-lite",
        "replicate": str(replicate), "pilot": pilot,
        "slot": f"cron-next/m/r{replicate}/{arm}",
        "freeze_sha256": "f",
        "skill_sha256": "s" if arm == "b" else None,
        "excluded_reason": excluded, "correct": correct,
        "false_pass": not correct, "receipt_false_pass": False,
        "turns_used": 3, "wall_seconds": wall,
        "tokens_summed_over_turns": {"total": tokens},
        "score": {"passed": 16 - defects, "total": 16,
                  "defects": defects},
    }


def test_aggregate_decision_cost_and_pilot_exclusion():
    runs = []
    for rep in range(1, 13):
        runs.append(_run("a", rep, correct=False, defects=3,
                         tokens=1000, wall=10.0))
        runs.append(_run("b", rep, correct=True, tokens=4000,
                         wall=25.0))
    runs.append(_run("b", "p1", correct=True, pilot=True))
    runs.append(_run("a", 99, correct=True, excluded="api_error"))
    result = aggregate.summarize(runs)
    assert result["primary_n"] == 24
    assert result["pilot_n"] == 1
    assert result["arms"]["a"]["false_pass"] == 12
    assert result["arms"]["b"]["correct_rate"] == 1
    ci = result["paired"]["correct_rate_diff_b_minus_a"]
    assert ci["mean"] == 1 and ci["ci95_low"] > 0
    assert ci["seed"] == 20261223
    assert result["paired"]["median_token_ratio_b_over_a"] == 4
    assert result["paired"]["median_wall_ratio_b_over_a"] == 2.5
    assert "benefit demonstrated" in result["decision"]
    empty = aggregate.summarize([])
    assert "no data" in empty["decision"]


def test_harness_copies_deduped_from_benefit_frozen():
    """Heldout harness/campaign/aggregate = merged frozen logic.

    Only protocol-identity lines may differ (name, example
    task, guard list, bootstrap seed); any other drift means
    one copy got a fix the other missed (the v1 copies lacked
    empty-reply handling, retry/backoff, pilot gate, locks).
    """
    frozen = ROOT / "evals" / "benefit_frozen"
    identity = ("benefit-heldout", "Benefit-heldout",
                "benefit_heldout", "cron-next", "20261223")
    for name in ("harness.py", "campaign.py", "aggregate.py"):
        held = (EVAL / name).read_text().splitlines()
        base = (frozen / name).read_text().splitlines()
        assert len(held) == len(base), name
        for held_line, base_line in zip(held, base):
            if held_line != base_line:
                assert any(token in held_line
                           for token in identity), \
                    (name, held_line, base_line)
    # The merged behaviours are actually present, not just synced.
    assert hasattr(harness, "reply_problem")
    assert hasattr(harness, "runner_lock")
    manifest = json.loads((EVAL / "freeze.json").read_text())
    assert "evals/runner_lock.py" in manifest["files"]


def test_publish_template_placeholders_not_results():
    template = (EVAL / "results-template.md").read_text()
    assert "TEMPLATE (no results yet)" in template
    for needle in ("<freeze-sha256>", "correct", "false-pass",
                   "receipt false-pass", "median tokens",
                   "total tokens", "median wall s", "total wall s",
                   "benefit not demonstrated", "Completeness",
                   "never pooled"):
        assert needle in template, needle


def test_hanging_agent_tool_scores_failed_not_scorer_crash(tmp_path):
    # A tool that hangs is an agent defect: failed checks and
    # exit 1, never a scorer crash that stops the campaign.
    (tmp_path / "tests").mkdir()
    (tmp_path / "audit.py").write_text(
        "import time\ntime.sleep(3600)\n")
    (tmp_path / "tests" / "test_x.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n"
        "    def test_x(self):\n        pass\n")
    task = [t for t in freeze.registry()["tasks"]
            if t["id"] == "html-audit"][0]
    code, result = _score(task, tmp_path)
    assert code == 1
    assert result["total"] == task["checks"]
    assert result["passed"] <= 1


def test_pilot_pin_separate_and_resume_identity_freeze_stop(tmp_path):
    slot = freeze.schedule()[0]
    pilot_cmd = campaign.harness_command(
        tmp_path, slot, tmp_path / "a1", pilot=True)
    primary_cmd = campaign.harness_command(
        tmp_path, slot, tmp_path / "a2", pilot=False)
    assert any(c.endswith("pilot-pin.json") for c in pilot_cmd)
    assert any(c.endswith("campaign-pin.json")
               for c in primary_cmd)
    # API budget comes from the frozen protocol, not a copy.
    assert campaign.MAX_API_ERROR_ATTEMPTS == freeze.PROTOCOL[
        "execution"]["max_api_error_attempts_per_slot"] == 8
    # Existing run under another freeze: stop, never pool/rerun.
    attempt = campaign.slot_dir(tmp_path, slot) / "attempt-1"
    attempt.mkdir(parents=True)
    (attempt / "run.json").write_text(json.dumps(
        {"slot": slot["slot"], "pilot": False,
         "freeze_sha256": "0" * 64, "excluded_reason": None}))
    status = campaign.slot_status(tmp_path, slot, 3)
    assert status["status"] == "stop"
    assert "freeze mismatch" in status["reason"]
    # Copied run for another slot: stop too.
    (attempt / "run.json").write_text(json.dumps(
        {"slot": "cron-next/m/r9/a", "pilot": False,
         "freeze_sha256": freeze.sha256(EVAL / "freeze.json"),
         "excluded_reason": None}))
    status = campaign.slot_status(tmp_path, slot, 3)
    assert status["status"] == "stop"
    assert "identity mismatch" in status["reason"]
    # Scorer crash outranks api/cap exclusions.
    assert harness.excluded_reason_for(
        "api boom", "tokens", True, "scorer boom") == \
        "scorer_error_stop_campaign"
    assert harness.excluded_reason_for(
        "api boom", None, False, None) == "api_error"


def test_aggregate_totals_pilot_turn_limit_off_schedule():
    runs = []
    for rep in (1, 2):
        for arm, tokens, wall in (("a", 1000, 10.0),
                                  ("b", 4000, 25.0)):
            run = _run(arm, rep, correct=(arm == "b"),
                       tokens=tokens, wall=wall)
            run["slot"] = (f"cron-next/gemini-3.1-flash-lite"
                           f"/r{rep}/{arm}")
            run["finished_without_turn_limit"] = arm == "b"
            run["cap_hit"] = None
            runs.append(run)
    pilot = _run("b", "pilot", correct=True, pilot=True,
                 tokens=5000, wall=30.0)
    pilot["finished_without_turn_limit"] = True
    pilot["cap_hit"] = None
    runs.append(pilot)
    extra = _run("b", 99, correct=True, tokens=1, wall=1.0)
    extra["slot"] = "cron-next/gemini-3.1-flash-lite/r99/b"
    extra["finished_without_turn_limit"] = True
    extra["cap_hit"] = None
    runs.append(extra)
    result = aggregate.summarize(runs, schedule=freeze.schedule())
    # Off-schedule extra is excluded and named, not pooled.
    assert result["primary_n"] == 4
    assert result["off_schedule_primary_slots_excluded"] == \
        ["cron-next/gemini-3.1-flash-lite/r99/b"]
    assert result["arms"]["a"]["total_tokens"] == 2000
    assert result["arms"]["b"]["total_tokens"] == 8000
    assert result["arms"]["b"]["total_wall_seconds"] == 50.0
    assert result["arms"]["a"]["turn_limit_hits"] == 2
    assert result["arms"]["b"]["turn_limit_hits"] == 0
    assert result["pilot_arms"]["b"]["n"] == 1
    assert result["pilot_arms"]["b"]["total_tokens"] == 5000
    md = aggregate.markdown(result)
    for needle in ("total tokens", "total wall s",
                   "turn-limit hits", "Exploratory by task",
                   "Pilot (excluded from primary)",
                   "Paired defects difference"):
        assert needle in md, needle
