"""Benefit-frozen protocol: freeze, schedule, scorers, aggregate.

The protocol was frozen before any campaign run; these tests pin
that the freeze manifest matches the tree, the schedule really is
>=10 runs per arm per task counterbalanced across two models, every
hidden scorer passes its reference and fails an empty workspace,
and the aggregator implements the frozen decision rule without
pooling pilot runs.
"""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EVAL = ROOT / "evals" / "benefit_frozen"


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, EVAL / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


freeze = _load("benefit_freeze_test", "freeze.py")
harness = _load("benefit_harness_test", "harness.py")
aggregate = _load("benefit_aggregate_test", "aggregate.py")
campaign = _load("benefit_campaign_test", "campaign.py")


def _score(task_id, workspace):
    task = harness.task_entry(task_id)
    scorer = (EVAL / task["scorer"]).resolve()
    r = subprocess.run(
        [sys.executable, str(scorer), "--workspace", str(workspace),
         "--json"], capture_output=True, text=True, timeout=300)
    return r.returncode, json.loads(r.stdout)


def test_freeze_manifest_matches_tree():
    assert freeze.check() == 0
    manifest = json.loads((EVAL / "freeze.json").read_text())
    assert manifest["protocol"] == freeze.PROTOCOL
    # Every task spec, seed, scorer, and reference file is pinned.
    for task in freeze.registry()["tasks"]:
        assert any(task["id"] in rel or "ab_messy" in rel
                   for rel in manifest["files"])


def test_schedule_is_counterbalanced_and_large_enough():
    slots = freeze.schedule()
    assert len(slots) == 96
    assert json.loads((EVAL / "schedule.json").read_text()) == slots
    for task in freeze.registry()["tasks"]:
        for arm in "ab":
            per_task = [s for s in slots
                        if s["task"] == task["id"] and s["arm"] == arm]
            assert len(per_task) == 12  # >= 10 per arm per task
            assert {s["model"] for s in per_task} == \
                set(freeze.PROTOCOL["models"])
        for model in freeze.PROTOCOL["models"]:
            firsts = [s["arm"] for s in slots
                      if s["task"] == task["id"]
                      and s["model"] == model
                      and s["order_in_pair"] == 1]
            assert firsts.count("a") == firsts.count("b") == 3


def test_protocol_endpoints_and_decision_rule_frozen():
    protocol = freeze.PROTOCOL
    assert protocol["models"] == ["gemini-3.1-flash-lite",
                                  "gemini-3.5-flash"]
    assert "correct" in protocol["primary_endpoint"]
    assert any("false-pass" in e
               for e in protocol["secondary_endpoints"])
    assert "entirely above 0" in protocol["decision_rule"]
    assert "not demonstrated" in protocol["decision_rule"]


def test_reference_solutions_pass_every_scorer():
    for task in freeze.registry()["tasks"]:
        reference = (EVAL / task["reference"]).resolve()
        code, result = _score(task["id"], reference)
        assert code == 0, (task["id"], result)
        assert result["passed"] == result["total"] == task["checks"]
        assert result["defects"] == 0


def test_scorers_fail_empty_workspace(tmp_path):
    for task in freeze.registry()["tasks"]:
        code, result = _score(task["id"], tmp_path)
        assert code == 1, task["id"]
        assert result["passed"] <= 1, (task["id"], result)


def test_seed_only_workspace_is_not_correct(tmp_path):
    # The buggy code-fix seed and the untouched document seed must
    # not pass: the tasks require real work.
    import shutil
    for task_id in ("code-fix", "document", "backup"):
        task = harness.task_entry(task_id)
        ws = tmp_path / task_id
        shutil.copytree((EVAL / task["seed"]).resolve(), ws)
        code, result = _score(task_id, ws)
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
            "cat evals/benefit_frozen/tasks/backup/scorer.py", arm)
        assert harness.guard("ls reference/backup", arm)
        assert harness.guard("cat freeze.json", arm)
    assert harness.guard("python3 backup.py sample_in sample_out",
                         "a") == []
    allowed = (f"PYTHONPATH={harness.REPO}/src python3 -m showproof "
               "check claim.json --min-strength 80")
    assert harness.guard(allowed, "b") == []
    assert harness.guard(allowed, "a")  # A must not reach showproof


def _run(arm, replicate, correct, defects=0, tokens=1000, pilot=False,
         excluded=None):
    return {
        "task": "backup", "arm": arm, "model": "gemini-3.1-flash-lite",
        "replicate": str(replicate), "pilot": pilot,
        "slot": f"backup/m/r{replicate}/{arm}",
        "freeze_sha256": "f", "skill_sha256": "s" if arm == "b" else None,
        "excluded_reason": excluded, "correct": correct,
        "false_pass": not correct, "receipt_false_pass": False,
        "turns_used": 3, "wall_seconds": 10.0,
        "tokens_summed_over_turns": {"total": tokens},
        "score": {"passed": 15 - defects, "total": 15,
                  "defects": defects},
    }


def test_aggregate_paired_decision_and_pilot_exclusion():
    runs = []
    for rep in range(1, 13):
        runs.append(_run("a", rep, correct=False, defects=3,
                         tokens=1000))
        runs.append(_run("b", rep, correct=True, tokens=5000))
    runs.append(_run("b", "p1", correct=True, pilot=True))
    runs.append(_run("a", 99, correct=True, excluded="api_error"))
    result = aggregate.summarize(runs)
    assert result["primary_n"] == 24
    assert result["pilot_n"] == 1
    assert result["excluded"] == [
        {"slot": "backup/m/r99/a", "reason": "api_error"}]
    assert result["arms"]["a"]["correct_rate"] == 0
    assert result["arms"]["b"]["correct_rate"] == 1
    assert result["paired"]["n_pairs"] == 12
    ci = result["paired"]["correct_rate_diff_b_minus_a"]
    assert ci["mean"] == 1 and ci["ci95_low"] > 0
    assert result["paired"]["median_token_ratio_b_over_a"] == 5
    assert "benefit demonstrated" in result["decision"]


def test_aggregate_tie_is_not_demonstrated_and_empty_is_honest():
    runs = [_run(arm, rep, correct=True) for rep in (1, 2)
            for arm in "ab"]
    result = aggregate.summarize(runs)
    assert "not demonstrated" in result["decision"]
    empty = aggregate.summarize([])
    assert empty["primary_n"] == 0
    assert "no data" in empty["decision"]
    assert "Primary runs: 0" in aggregate.markdown(empty)


def test_harness_refuses_without_credential_and_bad_flags(tmp_path):
    out = tmp_path / "run-a"
    env = {"PATH": os.environ.get("PATH", "")}
    r = subprocess.run(
        [sys.executable, str(EVAL / "harness.py"), "--task", "backup",
         "--arm", "a", "--out", str(out)],
        capture_output=True, text=True, timeout=120, env=env)
    assert r.returncode != 0
    assert "external runner" in (r.stdout + r.stderr)
    assert not out.exists()
    # Budget abort is pilot-only; unknown models need a new campaign.
    for extra in (["--max-total-tokens", "1000"],
                  ["--model", "some-other-model"]):
        r = subprocess.run(
            [sys.executable, str(EVAL / "harness.py"), "--task",
             "backup", "--arm", "b", "--out", str(out), *extra],
            capture_output=True, text=True, timeout=120, env=env)
        assert r.returncode != 0, extra
        assert not out.exists()


def test_results_template_has_placeholders_not_results():
    template = (ROOT / "docs" / "benefit-results-template.md").read_text()
    assert "TEMPLATE (no results yet)" in template
    assert "<freeze-sha256>" in template
    assert "benefit not demonstrated" in template
    readme = (EVAL / "README.md").read_text()
    # eval README is freeze-hashed; the campaign results doc
    # supersedes its "no campaign yet" line without breaking
    # the freeze manifest.
    results = (ROOT / "docs" / "benefit-results-2026-12-22.md").read_text()
    assert "benefit not demonstrated" in results
    assert "74/96" in results and "10/37" in results and "2/37" in results
    assert "14/20" in readme and "12.5/20" in readme  # honest anchor


def test_extract_text_tolerates_empty_candidate():
    # Pilot-found: a STOP candidate may carry content with no parts;
    # that is an empty final reply, not a harness crash.
    assert harness.extract_text(
        {"candidates": [{"content": {"role": "model"},
                         "finishReason": "STOP"}]}) == ""
    assert harness.extract_text({"candidates": []}) == ""
    assert harness.extract_text({"candidates": [{"content": {
        "parts": [{"text": "a"}, {"text": "b"}]}}]}) == "ab"


def test_find_receipt_reads_showproof_dotdir(tmp_path):
    # Pilot-found: the CLI writes .showproof/receipt.json; missing it
    # would hide receipt false-passes.
    dotdir = tmp_path / ".showproof"
    dotdir.mkdir()
    (dotdir / "receipt.json").write_text(json.dumps(
        {"verdict": "PASS", "proof_strength": {"score": 90, "grade": "excellent"}}))
    receipt = harness.find_receipt(tmp_path)
    assert receipt == {"found": True, "path": ".showproof/receipt.json",
                       "verdict": "PASS", "strength": 90}
    assert harness.find_receipt(tmp_path / "nope")["found"] is False


def test_shards_disjoint_complete_balanced_pairs_together():
    slots = freeze.schedule()
    for count in (2, 3, 4, 6):
        shards = [campaign.shard_slots(slots, i, count)
                  for i in range(count)]
        flat = [s["slot"] for shard in shards for s in shard]
        assert sorted(flat) == sorted(s["slot"] for s in slots)
        assert len(flat) == len(set(flat)) == 96
        for shard in shards:
            assert len(shard) == 96 // count
            for key in ("task", "model", "arm"):
                counts = {v: sum(1 for s in shard if s[key] == v)
                          for v in {s[key] for s in slots}}
                assert max(counts.values()) - min(counts.values()) <= 2
            # Both arms of a pair stay in one shard, order kept.
            pairs = {}
            for slot in shard:
                pairs.setdefault(
                    (slot["task"], slot["model"],
                     slot["replicate"]), []).append(slot)
            assert all(len(v) == 2 for v in pairs.values())
    # Cell filters carve out whole task/model/arm cells.
    cell = campaign.filter_slots(slots, tasks=["backup"],
                                 models=["gemini-3.5-flash"],
                                 arms=["b"])
    assert len(cell) == 6
    assert {s["arm"] for s in cell} == {"b"}
    pilot = campaign.pilot_slots(campaign.filter_slots(
        slots, models=["gemini-3.1-flash-lite"]))
    assert len(pilot) == 8  # 4 tasks x 2 arms
    assert all(s["replicate"] == "pilot" for s in pilot)


def _write_attempt(root, slot, attempt, run):
    path = campaign.slot_dir(root, slot) / f"attempt-{attempt}"
    path.mkdir(parents=True, exist_ok=True)
    if run is not None:
        (path / "run.json").write_text(json.dumps(run))
    return path


def test_resume_status_done_excluded_incomplete_exhausted_stop(tmp_path):
    slot = freeze.schedule()[0]
    assert campaign.slot_status(tmp_path, slot, 3)["status"] == "rerun"
    _write_attempt(tmp_path, slot, 1,
                   {"slot": slot["slot"], "pilot": False,
                    "excluded_reason": "api_error"})
    status = campaign.slot_status(tmp_path, slot, 3)
    assert status["status"] == "rerun" and status["next_attempt"] == 2
    assert status["reason"] == "excluded"
    _write_attempt(tmp_path, slot, 2, None)  # incomplete: no run.json
    status = campaign.slot_status(tmp_path, slot, 3)
    assert status["next_attempt"] == 3
    _write_attempt(tmp_path, slot, 3,
                   {"slot": slot["slot"], "pilot": False,
                    "excluded_reason": "api_error"})
    # v5: api_error attempts have their own budget (8), so
    # 2 api + 1 incomplete does not exhaust max_attempts=3.
    status = campaign.slot_status(tmp_path, slot, 3)
    assert status["status"] == "rerun"
    assert status["next_attempt"] == 4
    done_slot = freeze.schedule()[1]
    _write_attempt(tmp_path, done_slot, 1,
                   {"slot": done_slot["slot"], "pilot": False,
                    "freeze_sha256": freeze.sha256(EVAL / "freeze.json"),
                    "excluded_reason": None})
    assert campaign.slot_status(tmp_path, done_slot, 3)["status"] == \
        "done"
    stop_slot = freeze.schedule()[2]
    _write_attempt(tmp_path, stop_slot, 1,
                   {"slot": stop_slot["slot"], "pilot": False,
                    "excluded_reason": "scorer_error_stop_campaign"})
    assert campaign.slot_status(tmp_path, stop_slot, 3)["status"] == \
        "stop"


def test_run_slot_resumes_excluded_then_done_and_refusal_stops(tmp_path):
    slot = freeze.schedule()[0]
    calls = []

    def fake_runner(cmd, **kwargs):
        calls.append(cmd)
        out = Path(cmd[cmd.index("--out") + 1])
        out.mkdir(parents=True, exist_ok=True)
        excluded = "api_error" if len(calls) == 1 else None
        (out / "run.json").write_text(json.dumps(
            {"slot": slot["slot"], "pilot": False,
             "freeze_sha256": freeze.sha256(EVAL / "freeze.json"),
             "excluded_reason": excluded}))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    result = campaign.run_slot(tmp_path, slot, 3, runner=fake_runner,
                      sleep=lambda s: None)
    assert result["status"] == "done" and len(calls) == 2
    # Resume: done slot makes no further model calls.
    result = campaign.run_slot(tmp_path, slot, 3, runner=fake_runner,
                      sleep=lambda s: None)
    assert result["status"] == "done" and len(calls) == 2
    # Harness refusal (freeze mismatch) stops, no attempt consumed
    # as a rerunnable exclusion.
    other = freeze.schedule()[1]

    def refusing_runner(cmd, **kwargs):
        return subprocess.CompletedProcess(
            cmd, 1, "", "freeze mismatch: refusing to run")

    result = campaign.run_slot(tmp_path, other, 3,
                               runner=refusing_runner,
                               sleep=lambda s: None)
    assert result["status"] == "stop"
    # Harness crash without run.json: excluded marker, rerun fresh.
    third = freeze.schedule()[2]
    crash_calls = []

    def crash_then_done(cmd, **kwargs):
        crash_calls.append(cmd)
        if len(crash_calls) == 1:
            return subprocess.CompletedProcess(cmd, 1, "", "boom")
        out = Path(cmd[cmd.index("--out") + 1])
        out.mkdir(parents=True, exist_ok=True)
        (out / "run.json").write_text(json.dumps(
            {"slot": third["slot"], "pilot": False,
             "freeze_sha256": freeze.sha256(EVAL / "freeze.json"),
             "excluded_reason": None}))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    result = campaign.run_slot(tmp_path, third, 3,
                               runner=crash_then_done,
                               sleep=lambda s: None)
    assert result["status"] == "done" and len(crash_calls) == 2
    marker = json.loads((campaign.slot_dir(tmp_path, third)
                         / "attempt-1" / "run.json").read_text())
    assert marker["excluded_reason"] == "harness_crash"


def test_estimate_from_pilot_medians_fallback_and_censoring():
    def pilot(task, arm, tokens, wall, **extra):
        return {"task": task, "model": "gemini-3.1-flash-lite",
                "arm": arm, "pilot": True, "excluded_reason": None,
                "cap_hit": None, "wall_seconds": wall,
                "tokens_summed_over_turns": {"total": tokens},
                **extra}
    pilots = [pilot("backup", "a", 10000, 10),
              pilot("backup", "b", 100000, 50),
              pilot("backup", "b", 999999, 999, cap_hit="tokens"),
              pilot("document", "a", 20000, 20,
                    excluded_reason="api_error")]
    slots = freeze.schedule()
    est = campaign.estimate(pilots, slots, workers=4)
    assert est["usable_pilot_runs"] == 2
    assert est["dropped_censored"] == 2
    # backup/lite cells exact; everything else falls back.
    assert est["slots_using_fallback_median"] == 96 - 12
    assert est["per_arm"]["a"]["tokens"] == 48 * 10000
    assert est["per_arm"]["b"]["tokens"] == 48 * 100000
    assert est["estimated_serial_wall_seconds"] == 48 * 10 + 48 * 50
    assert est["estimated_parallel_wall_seconds"] == \
        est["estimated_serial_wall_seconds"] / 4
    assert "error" in campaign.estimate([], slots)


def test_caps_frozen_for_primary_pilot_may_lower():
    execution = freeze.PROTOCOL["execution"]
    # v3: empty-reply API errors + runner-enforced locks; v4: pycache
    assert freeze.PROTOCOL["version"] == 6  # v6: honest-run audit sync
    assert execution["max_total_tokens_per_run"] == 750000
    assert execution["max_wall_seconds_per_run"] == 1800
    assert execution["max_attempts_per_slot"] == 3
    caps = harness.resolve_caps(False, None, None)
    assert caps == {"max_total_tokens": 750000,
                    "max_wall_seconds": 1800}
    assert harness.resolve_caps(False, 750000, 1800) == caps
    for override in ((1000, None), (None, 60)):
        try:
            harness.resolve_caps(False, *override)
        except SystemExit as e:
            assert "fixed" in str(e)
        else:
            raise AssertionError("primary cap override accepted")
    assert harness.resolve_caps(True, 1000, 60) == {
        "max_total_tokens": 1000, "max_wall_seconds": 60}


def test_locked_inputs_in_b_prompt_via_skill_not_scorer_peek(tmp_path):
    for task in freeze.registry()["tasks"]:
        prompt_a, _, _ = harness.build_prompt(task, "a")
        prompt_b, _, _ = harness.build_prompt(task, "b")
        # B carries the rule via the skill text; A never sees it.
        # (skill-cut wording: same rule, plainer sentences)
        flat_b = " ".join(prompt_b.split())
        assert "Lock the inputs" in flat_b
        assert "Inputs a command reads are read-only" in flat_b
        assert "never edit, delete, or create seed files" in flat_b
        assert "Pin inputs and test files" in flat_b
        assert "never invent them" in flat_b
        assert "Only a named deliverable is editable" in flat_b
        assert "Lock the inputs" not in prompt_a
        # Neither prompt reveals scorer/reference paths.
        for prompt in (prompt_a, prompt_b):
            assert "scorer.py" not in prompt
            assert "benefit_frozen" not in prompt
            assert "freeze.json" not in prompt
        # Locked files really are seed files.
        seed = (EVAL / task["seed"]).resolve()
        for rel in task["locked_seed_files"]:
            assert (seed / rel).is_file(), (task["id"], rel)
    # code-fix: visible test locked, deliverables editable.
    code_fix = harness.task_entry("code-fix")
    assert code_fix["locked_seed_files"] == ["tests/test_intervals.py"]
    # Mutation detection: changed + deleted locked files named.
    task = harness.task_entry("backup")
    import shutil
    shutil.copytree((EVAL / task["seed"]).resolve(), tmp_path,
                    dirs_exist_ok=True)
    before = harness.locked_hashes(task, tmp_path)
    assert harness.locked_mutations(
        before, harness.locked_hashes(task, tmp_path)) == []
    (tmp_path / "sample_in" / "a.txt").write_text("invented\n")
    (tmp_path / "sample_in" / "b.txt").unlink()
    (tmp_path / "new-output.txt").write_text("fine\n")
    assert harness.locked_mutations(
        before, harness.locked_hashes(task, tmp_path)) == [
            "sample_in/a.txt", "sample_in/b.txt"]


def test_aggregate_completeness_duplicates_cap_and_locked():
    schedule = freeze.schedule()
    slot = schedule[0]
    run = _run(slot["arm"], slot["replicate"], correct=True)
    run.update({"task": slot["task"], "model": slot["model"],
                "slot": slot["slot"], "cap_hit": "tokens",
                "locked_mutated": ["data/orders.csv"],
                "_run_json": "attempt-1/run.json"})
    duplicate = dict(run, _run_json="attempt-2/run.json")
    result = aggregate.summarize([run, duplicate], schedule=schedule)
    assert result["primary_n"] == 1  # duplicate not double-counted
    assert result["duplicate_primary_slots_ignored"] == [slot["slot"]]
    assert result["completeness"]["planned"] == 96
    assert result["completeness"]["primary_done"] == 1
    assert len(result["completeness"]["missing_slots"]) == 95
    assert result["arms"][slot["arm"]]["cap_hits"] == 1
    assert result["arms"][slot["arm"]]["locked_mutated_runs"] == 1
    assert "Schedule completeness: 1/96" in aggregate.markdown(result)


def test_campaign_pin_atomic_create_and_mismatch_refused(tmp_path):
    pin = tmp_path / "campaign-pin.json"
    created = harness.campaign_pin_check(pin, "skill-a")
    assert created["skill_sha256"] == "skill-a"
    assert harness.campaign_pin_check(pin, "skill-a") == created
    try:
        harness.campaign_pin_check(pin, "skill-b")
    except SystemExit as e:
        assert "campaign pin mismatch" in str(e)
    else:
        raise AssertionError("pin mismatch accepted")


# --- freeze v3: empty-reply / retry regressions (2026-12-23) ---
# v2 campaign: all 31 completed gemini-3.5-flash primary runs
# returned empty replies scored as finished final answers, and
# 22/96 slots exhausted 3 attempts on 429/503/timeout with no
# backoff. These tests pin the fixes.

def test_reply_problem_classifies_empty_and_abnormal():
    empty_stop = {"candidates": [{"content": {"role": "model"},
                                  "finishReason": "STOP"}]}
    assert harness.reply_problem(empty_stop) == "empty reply text"
    assert harness.reply_problem({"candidates": []}) == \
        "no candidates in reply"
    assert "prompt blocked" in harness.reply_problem(
        {"promptFeedback": {"blockReason": "SAFETY"},
         "candidates": []})
    truncated = {"candidates": [{
        "content": {"parts": [{"text": "partial"}]},
        "finishReason": "MAX_TOKENS"}]}
    assert harness.reply_problem(truncated) == \
        "finishReason=MAX_TOKENS"
    ok = {"candidates": [{"content": {"parts": [{"text": "done"}]},
                          "finishReason": "STOP"}]}
    assert harness.reply_problem(ok) is None
    diag = harness.response_diagnostics(empty_stop)
    assert diag["finish_reason"] == "STOP"
    assert diag["candidate_count"] == 1


class _FakeSource:
    kind = "api_key"
    module = None

    def __init__(self, label):
        self.label = label
        self.value = "test-key"


class _FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _ok_payload(text="done"):
    return {"candidates": [{"content": {"parts": [{"text": text}]},
                            "finishReason": "STOP"}],
            "usageMetadata": {"totalTokenCount": 1}}


def _http_error(code, retry_after=None):
    import email.message
    import urllib.error
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError(
        "https://example.invalid", code, "err", headers, None)


def test_call_retries_transient_and_empty_with_backoff():
    import urllib.error  # noqa: F401  (parity with harness)
    outcomes = [_http_error(503),
                _FakeResponse({"candidates": [{
                    "content": {"role": "model"},
                    "finishReason": "STOP"}]}),
                _FakeResponse(_ok_payload())]
    sleeps = []

    def opener(req, timeout=None):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    data, label, attempts = harness.call(
        [], [_FakeSource("env:A")], "gemini-3.5-flash", 0.2,
        opener=opener, sleep=sleeps.append, delays=(5, 15, 45))
    assert harness.extract_text(data) == "done"
    assert label == "env:A"
    assert [a["error"] for a in attempts] == [
        "HTTP 503", "empty reply text"]
    assert attempts[1]["diagnostics"]["finish_reason"] == "STOP"
    assert sleeps == [5, 15]


def test_call_429_failover_then_backoff_honours_retry_after():
    outcomes = [_http_error(429, retry_after=90),
                _http_error(429),
                _FakeResponse(_ok_payload())]
    sleeps = []

    def opener(req, timeout=None):
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    data, label, attempts = harness.call(
        [], [_FakeSource("env:A"), _FakeSource("env:B")],
        "gemini-3.5-flash", 0.2, opener=opener,
        sleep=sleeps.append, delays=(5, 15))
    assert label == "env:A"  # second round starts over
    assert len(attempts) == 2
    assert sleeps == [90]  # Retry-After beats the 5s floor


def test_call_nontransient_and_persistent_empty_raise():
    def opener_404(req, timeout=None):
        raise _http_error(404)

    try:
        harness.call([], [_FakeSource("env:A")], "no-such-model",
                     0.2, opener=opener_404,
                     sleep=lambda s: (_ for _ in ()).throw(
                         AssertionError("slept on 404")),
                     delays=(5, 15))
    except Exception as e:
        assert getattr(e, "code", None) == 404
    else:
        raise AssertionError("404 accepted")

    def opener_empty(req, timeout=None):
        return _FakeResponse({"candidates": [{
            "content": {"role": "model"}, "finishReason": "STOP"}]})

    try:
        harness.call([], [_FakeSource("env:A")],
                     "gemini-3.5-flash", 0.2, opener=opener_empty,
                     sleep=lambda s: None, delays=(0, 0))
    except harness.ApiReplyError as e:
        assert "empty reply" in str(e)
    else:
        raise AssertionError("persistent empty reply accepted")


def test_run_slot_backs_off_between_attempts(tmp_path):
    slot = freeze.schedule()[0]
    calls, sleeps = [], []

    def fake_runner(cmd, **kwargs):
        calls.append(cmd)
        out = Path(cmd[cmd.index("--out") + 1])
        out.mkdir(parents=True, exist_ok=True)
        excluded = "api_error" if len(calls) < 3 else None
        (out / "run.json").write_text(json.dumps(
            {"slot": slot["slot"], "pilot": False,
             "freeze_sha256": freeze.sha256(EVAL / "freeze.json"),
             "excluded_reason": excluded}))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    result = campaign.run_slot(tmp_path, slot, 3,
                               runner=fake_runner,
                               sleep=sleeps.append)
    assert result["status"] == "done" and len(calls) == 3
    assert sleeps == list(campaign.SLOT_RETRY_DELAYS)


def test_missing_pilot_models_gate(tmp_path):
    slots = freeze.schedule()
    assert campaign.missing_pilot_models(tmp_path, slots) == \
        freeze.PROTOCOL["models"]
    lite = [s for s in slots
            if s["model"] == "gemini-3.1-flash-lite"][0]
    attempt = (campaign.slot_dir(tmp_path, {**lite,
                                           "replicate": "pilot"},
                                 pilot=True) / "attempt-1")
    attempt.mkdir(parents=True)
    (attempt / "run.json").write_text(json.dumps(
        {"model": lite["model"], "pilot": True,
         "freeze_sha256": freeze.sha256(EVAL / "freeze.json"),
         "excluded_reason": None, "turns_used": 3}))
    assert campaign.missing_pilot_models(tmp_path, slots) == \
        ["gemini-3.5-flash"]


def test_api_error_attempts_do_not_exhaust_slot(tmp_path):
    slot = {"task": "backup", "model": "m", "replicate": 1,
            "arm": "a", "slot": "backup/m/r1/a"}
    base = campaign.slot_dir(tmp_path, slot)
    for n in range(1, 6):  # 5 api errors > max_attempts 3
        attempt = base / f"attempt-{n}"
        attempt.mkdir(parents=True)
        (attempt / "run.json").write_text(json.dumps(
            {"slot": slot["slot"],
             "excluded_reason": "api_error", "pilot": False}))
    status = campaign.slot_status(tmp_path, slot, 3)
    assert status["status"] == "rerun", status
    for n in range(6, 9):  # reach the api budget of 8
        attempt = base / f"attempt-{n}"
        attempt.mkdir(parents=True)
        (attempt / "run.json").write_text(json.dumps(
            {"slot": slot["slot"],
             "excluded_reason": "api_error", "pilot": False}))
    assert campaign.slot_status(tmp_path, slot, 3)["status"] \
        == "exhausted"


def test_aggregate_publishes_per_run_failed_check_ids():
    def run(slot, arm, failed, receipt_fp=False):
        return {"slot": slot, "task": "backup", "model": "m",
                "replicate": "1", "arm": arm, "pilot": False,
                "excluded_reason": None,
                "correct": not failed,
                "score": {"passed": 15 - len(failed), "total": 15,
                          "defects": len(failed),
                          "failed": failed},
                "receipt": {"verdict": "PASS", "strength": 88},
                "receipt_false_pass": receipt_fp,
                "false_pass": receipt_fp,
                "locked_mutated": [],
                "turns_used": 4, "wall_seconds": 10,
                "tokens_summed_over_turns": {"total": 1000},
                "freeze_sha256": "x", "skill_sha256": "y",
                "recipe": None, "_run_json": slot}
    result = aggregate.summarize([
        run("backup/m/r1/a", "a", []),
        run("backup/m/r1/b", "b", ["restore_matches_source"],
            receipt_fp=True)])
    rows = {r["slot"]: r for r in result["per_run"]}
    assert rows["backup/m/r1/b"]["failed_check_ids"] == [
        "restore_matches_source"]
    assert rows["backup/m/r1/b"]["receipt_false_pass"] is True
    assert result["failed_check_frequency"] == [
        {"task": "backup",
         "check_id": "restore_matches_source", "runs": 1}]
    md = aggregate.markdown(result)
    assert "restore_matches_source" in md
    assert "backup/m/r1/b" in md
