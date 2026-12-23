#!/usr/bin/env python3
"""Freeze manifest for the benefit-heldout protocol.

The task texts, seeds, hidden scorers, reference solutions, harness,
aggregator, registry, schedule, and the protocol constants below are
frozen together: ``freeze.json`` pins a sha256 for every file, and
the harness refuses to run when the tree no longer matches. Changing
any of it after runs have started invalidates the campaign; a change
before a campaign means a new freeze version, regenerated here,
with the reason recorded in the commit.

The treatment (skill + recipe text, showproof code) is deliberately
NOT in the freeze: it is what a campaign measures. Instead each run
records the repo HEAD and the skill/recipe sha256, and a campaign
must hold them constant (see harness.py --campaign-pin).

  python3 freeze.py --write   # regenerate schedule.json + freeze.json
  python3 freeze.py --check   # verify tree matches freeze.json
"""

import argparse
import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

PROTOCOL = {
    "version": 5,
    "version_note": "v2 (2026-12-23, before any model call): "
        "refreeze after the harness/skill merge landed, as the "
        "v1 launch gate required. The harness/campaign/aggregate "
        "copies here are synced to the merged benefit_frozen "
        "logic (only protocol-identity lines differ): "
        "empty/abnormal replies are API errors with in-call "
        "retry/backoff, a primary campaign needs a completed "
        "pilot per model, and locked inputs/tests are "
        "runner-enforced read-only before the first model call, "
        "so correct also requires the runner lock stayed intact "
        "(tampering forces incorrect, never an exclusion). "
        "Tasks, seeds, scorers, models, caps and the decision "
        "rule are unchanged from v1; no v1 runs exist to pool. "
        "v3 (2026-12-23, after 2 pilot runs, before any "
        "primary run): the pilot caught a runner-lock false "
        "positive -- running visible tests wrote "
        "tests/__pycache__ into the locked tree on a root "
        "runner and both cron-next pilot arms stopped turn 1 "
        "as tamper. Model shell commands now run with "
        "PYTHONDONTWRITEBYTECODE=1; a planted __pycache__ "
        "still fails the entry check. Tasks, seeds, scorers, "
        "models, caps, endpoints and the decision rule are "
        "unchanged; v2 pilot runs are discarded, not pooled, "
        "and the pilot restarts in a fresh root. "
        "v4 (2026-12-23, before any primary run): synced "
        "campaign/aggregate copies gain the API-error attempt "
        "budget (8, does not exhaust a slot) and per-run "
        "failed check ID publishing; tasks, seeds, scorers, "
        "models, caps and decision rule unchanged. "
        "v5 (2026-12-23, before any primary run): honest-run "
        "audit fixes only -- a hanging or malformed-shape agent "
        "tool scores as failed checks, never a scorer crash/"
        "campaign stop (validate.py now proves malformed shape; "
        "contamination scan covers skill+recipes+CLI); pilot "
        "runs pin separately and cannot poison the primary pin; "
        "resume stops on slot-identity/freeze mismatch in "
        "existing runs instead of pooling across freezes; "
        "run.json writes are atomic; the API-error budget is "
        "read from this protocol; aggregate publishes total "
        "tokens/wall, turn-limit hits, pilot and exploratory "
        "sections, and excludes off-schedule runs. Tasks, "
        "seeds, check IDs/counts, models, caps, endpoints and "
        "the decision rule are unchanged; no primary runs "
        "exist to pool, and any v4 pilot root is discarded "
        "(pilot gate requires the current freeze hash).",
    "frozen_on": "2026-12-23",
    "held_out_rationale": "The 2026-12-22 campaign tasks "
        "(messy-reconcile, backup, code-fix, document in "
        "evals/benefit_frozen/) were used to tune the skill "
        "afterwards, so rerunning them cannot separate a real "
        "improvement from overfitting to those tasks/scorers. "
        "These four tasks (cron-next, inventory-snapshot, "
        "release-notes, html-audit) were authored fresh on "
        "2026-12-23, after that tuning, in different domains "
        "with different seeds, fixtures, and hidden scorers; "
        "none of the tuned tasks, seeds, or scorer fixtures is "
        "reused. The skill/recipes must not mention these task "
        "ids or fixtures (validate.py enforces this at freeze "
        "time and it must be re-checked at campaign launch); "
        "any tuning against these tasks before the campaign "
        "invalidates the held-out claim and requires a new "
        "task set, not a refreeze.",
    "launch_gate": "DO NOT RUN the primary campaign until "
        "validate.py is green at launch, a pilot per model has "
        "completed under the campaign root (the campaign "
        "refuses a primary --run without one), and the "
        "treatment is pinned (--campaign-pin on first B run; "
        "no skill edits after). The harness/skill merge landed "
        "2026-12-23 and this v2 refreeze records it; preparing, "
        "freezing and pilot runs are not a primary start, and "
        "pilot runs are plumbing only and never pooled.",
    "arms": {
        "a": "task only; no showproof mention, no skill text",
        "b": "task + skills/showproof/SKILL.md (locked-inputs rule: "
             "seed/sample data and visible tests are read-only, "
             "never edited/weakened/deleted or swapped for invented "
             "data; only a file named deliverable to fix/complete "
             "is editable) + the task's recipe + prove-done "
             "instruction; CLI from the pinned repo",
    },
    "models": ["gemini-3.1-flash-lite", "gemini-3.5-flash"],
    "model_note": "same models/temperature as the 2026-12-22 "
                  "campaign for comparability. No model "
                  "substitution mid-campaign; a substitute is "
                  "a new campaign.",
    "temperature": 0.2,
    "replicates_per_task_model_arm": 6,
    "planned_runs_total": 96,
    "planned_runs_per_arm": 48,
    "planned_runs_per_arm_per_task": 12,
    "order": "paired by (task, model, replicate); AB/BA order "
             "counterbalanced 3/3 inside every (task, model) cell "
             "by the frozen schedule",
    "primary_endpoint": "correct = every hidden check passes AND "
                        "the runner lock stayed intact; "
                        "paired B-minus-A correct-rate difference "
                        "pooled over tasks/models/replicates",
    "secondary_endpoints": [
        "defects per run (failed hidden checks)",
        "false-pass rate: agent delivered a final answer while "
        "not correct",
        "receipt false-pass rate (arm B): receipt PASS at strength "
        ">= 80 while not correct",
        "tokens summed over turns (per-arm median and total, "
        "paired median ratio B/A)",
        "wall seconds (per-arm median and total, paired median "
        "ratio B/A), turns used",
    ],
    "decision_rule": "benefit is claimed only if the paired "
                     "correct-rate difference's 95% bootstrap CI "
                     "lies entirely above 0; otherwise the result "
                     "is 'benefit not demonstrated' (not 'no "
                     "benefit'). Cost endpoints are reported "
                     "regardless of the correctness outcome. "
                     "Per-task/per-model splits are exploratory.",
    "exclusions": "API error (including an empty/abnormal "
                  "reply: no candidate, prompt block, "
                  "non-STOP finish, or empty text) / "
                  "all-credentials 429 / harness crash "
                  "before a final answer: slot excluded, recorded, "
                  "rerun fresh (max attempts per slot in execution). "
                  "Turn-limit and per-run cap-hit runs are included "
                  "as scored (correct only if every hidden check "
                  "passes), never excluded or rerun for cost. "
                  "Pilot runs are never part of the primary set. "
                  "A scorer crash stops the campaign: fixing it "
                  "means a new freeze version and a restart.",
    "execution": {
        "max_total_tokens_per_run": 750000,
        "max_wall_seconds_per_run": 1800,
        "max_attempts_per_slot": 3,
        "max_api_error_attempts_per_slot": 8,
        "api_retry": "transient HTTP 429/500/502/503/504, "
                     "timeouts and empty/abnormal replies "
                     "retry in-call across credentials with "
                     "5/15/45/120s backoff (Retry-After "
                     "honoured, capped 300s); non-transient "
                     "HTTP errors raise at once; slot "
                     "attempts back off 120s/300s between "
                     "tries; exhausted slots resume by "
                     "rerunning --run with a higher "
                     "--max-attempts, attempts never "
                     "overwritten",
        "pilot_gate": "a primary campaign refuses to start "
                      "until each model in the selected "
                      "slots has a completed (non-excluded) "
                      "pilot run under the campaign root, "
                      "unless --skip-pilot-check is passed",
        "caps_note": "symmetric safety ceilings for both arms, "
                     "fixed for primary runs (CLI override refused; "
                     "pilot may lower them), unchanged from the "
                     "2026-12-22 campaign so cost truncation "
                     "cannot differ between campaigns.",
        "sharding": "campaign.py shards by (task, model, "
                    "replicate) pair, greedily balanced so each shard "
                    "mixes tasks/models/arms and AB/BA order "
                    "inside a pair stays with one worker; "
                    "--task/--model/--arm filters can also carve "
                    "out whole cells for a worker",
        "resume": "campaign.py skips slots with a non-excluded "
                  "primary run.json whose slot identity and "
                  "freeze_sha256 match this freeze, reruns "
                  "excluded/incomplete slots into a fresh "
                  "attempt-N dir (never overwrites an attempt; "
                  "run.json is written atomically), and stops "
                  "the campaign on a scorer error, an identity/"
                  "freeze mismatch in existing runs (fresh root; "
                  "never pool across freezes), or a pin mismatch. "
                  "Pilot runs pin separately (pilot-pin.json) and "
                  "never create the primary campaign pin",
        "aggregate": "python3 evals/benefit_heldout/campaign.py "
                     "--root CAMPAIGN_DIR --aggregate",
        "estimate": "pilot runs (excluded from primary) feed "
                    "campaign.py --estimate-from PILOT_DIR; "
                    "per task/model/arm medians with pooled "
                    "fallbacks extrapolate tokens/wall to the "
                    "remaining schedule",
        "locked_inputs": "before the first model call the runner "
                         "locks tasks.json locked_seed_files "
                         "read-only in both arms (evals/"
                         "runner_lock.py): file blocks into the "
                         "locked tree are refused, hashes+strict "
                         "identity are pinned in a manifest "
                         "outside the workspace whose digest the "
                         "runner holds, and the lock is "
                         "re-verified after every turn. Edited/"
                         "deleted inputs or test tampering "
                         "(writable-again files/dirs, entries "
                         "added to a locked directory, root "
                         "conftest/sitecustomize/.pth/showproof "
                         "plants) stop the run and force it "
                         "incorrect, never an exclusion. The B "
                         "prompt carries the rule via the skill "
                         "text only; the harness never reveals "
                         "scorer/reference paths or the lock "
                         "manifest to either arm.",
    },
    "scoring": "deterministic hidden checks only, no LLM judge; "
               "scorers validated 100% on reference/, near-zero "
               "on an empty workspace, not-correct on seed-only, "
               "and crash-free on broken-tool and malformed-"
               "shape workspaces (validate.py) before freezing; "
               "a hanging agent tool times out as failed checks, "
               "never as a scorer crash",
    "publish": "results-template.md is "
               "pinned in this freeze; the results doc must be "
               "published from it whatever the outcome, with "
               "correct, false-pass, receipt false-pass, wall "
               "time, and tokens per arm plus completeness/"
               "missing slots. Do not edit the decision-rule "
               "wording to fit the outcome.",
    "bootstrap": {"resamples": 10000, "seed": 20261223},
}


def registry():
    return json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))


def schedule():
    """Deterministic counterbalanced run order (96 slots)."""
    slots = []
    for task in registry()["tasks"]:
        for model in PROTOCOL["models"]:
            for rep in range(1, PROTOCOL["replicates_per_task_model_arm"] + 1):
                order = "ab" if rep % 2 == 1 else "ba"
                for arm in order:
                    slots.append({
                        "slot": f"{task['id']}/{model}/r{rep}/{arm}",
                        "task": task["id"], "model": model,
                        "replicate": rep, "arm": arm,
                        "order_in_pair": order.index(arm) + 1,
                    })
    return slots


def frozen_files():
    """Relative-to-repo paths whose bytes the freeze pins."""
    paths = [HERE / name for name in
             ("tasks.json", "freeze.py", "harness.py", "aggregate.py",
              "campaign.py", "schedule.json", "README.md",
              "validate.py", "results-template.md")]
    # Shared runner code the harness loads: pin its bytes too,
    # exactly as benefit_frozen does, so the copies cannot drift.
    paths.append(REPO / "evals" / "runner_lock.py")
    paths.append(REPO / "evals" / "ab_messy_reconcile"
                 / "harness.py")
    for task in registry()["tasks"]:
        for key in ("task", "scorer"):
            paths.append((HERE / task[key]).resolve())
        for key in ("seed", "reference"):
            base = (HERE / task[key]).resolve()
            paths.extend(p for p in sorted(base.rglob("*"))
                         if p.is_file() and "__pycache__" not in p.parts)
    seen, out = set(), []
    for p in paths:
        rel = p.relative_to(REPO).as_posix()
        if rel not in seen:
            seen.add(rel)
            out.append((rel, p))
    return sorted(out)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def build_manifest():
    return {
        "protocol": PROTOCOL,
        "files": {rel: sha256(p) for rel, p in frozen_files()},
    }


def write():
    (HERE / "schedule.json").write_text(
        json.dumps(schedule(), indent=2) + "\n", encoding="utf-8")
    manifest = build_manifest()
    (HERE / "freeze.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"froze {len(manifest['files'])} files, "
          f"{len(schedule())} planned runs")
    return 0


def check():
    freeze_path = HERE / "freeze.json"
    if not freeze_path.is_file():
        print("freeze.json missing; run freeze.py --write",
              file=sys.stderr)
        return 1
    recorded = json.loads(freeze_path.read_text(encoding="utf-8"))
    problems = []
    if recorded.get("protocol") != PROTOCOL:
        problems.append("protocol constants differ from freeze.json")
    current = {rel: sha256(p) for rel, p in frozen_files()}
    for rel, digest in recorded.get("files", {}).items():
        if rel not in current:
            problems.append(f"missing frozen file: {rel}")
        elif current[rel] != digest:
            problems.append(f"changed since freeze: {rel}")
    for rel in current:
        if rel not in recorded.get("files", {}):
            problems.append(f"new file not in freeze: {rel}")
    if problems:
        print("FREEZE MISMATCH", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print(f"freeze ok: {len(current)} files match freeze.json")
    return 0


def main():
    ap = argparse.ArgumentParser()
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true")
    group.add_argument("--check", action="store_true")
    args = ap.parse_args()
    return write() if args.write else check()


if __name__ == "__main__":
    raise SystemExit(main())
