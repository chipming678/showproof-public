#!/usr/bin/env python3
"""Freeze manifest for the benefit protocol.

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
    "version": 6,
    "version_note": "v3 (2026-12-23, after the v2 campaign) "
                    "combines two fixes frozen together: "
                    "empty/abnormal model replies are API "
                    "errors, never final answers; transient "
                    "429/5xx/timeout failures retry in-call "
                    "with backoff and slot attempts back off "
                    "between tries; a primary campaign needs "
                    "a completed pilot per model; and locked "
                    "inputs/tests are runner-enforced read-only "
                    "before the first model call, so correct "
                    "also requires the runner lock stayed "
                    "intact. Tasks, models, caps and the "
                    "decision rule are unchanged from v2. The "
                    "v2 campaign is not resumable or poolable "
                    "under v3 (its gemini-3.5-flash runs are "
                    "empty-reply artefacts and its locks were "
                    "diagnostic only); a v3 campaign starts in "
                    "a fresh root. v4 (2026-12-23, before any "
                    "v3 primary run): model shell commands run "
                    "with PYTHONDONTWRITEBYTECODE=1 so running "
                    "visible tests cannot write __pycache__ "
                    "into the locked tree and false-report "
                    "tampering on a root runner (held-out "
                    "pilot finding); protocol constants, "
                    "tasks, endpoints and decision rule "
                    "unchanged from v3. v5 (2026-12-23, "
                    "before any v4 primary run): API-error "
                    "attempts have their own budget (8) and do "
                    "not exhaust a slot's attempts; aggregate "
                    "publishes per-run failed check IDs so "
                    "false-pass causes are auditable from the "
                    "report alone. Tasks, models, caps and "
                    "decision rule unchanged. "
                    "v6 (2026-12-23, before any v5 primary run): "
                    "shared harness/campaign/aggregate synced "
                    "with the held-out honest-run audit (pilot "
                    "pin separate from primary pin, resume stops "
                    "on slot-identity/freeze mismatch, atomic "
                    "run.json, API-error budget read from this "
                    "protocol, aggregate totals/pilot/exploratory "
                    "and off-schedule exclusion, scorer error "
                    "outranks api exclusion). Tasks, models, "
                    "caps, endpoints and decision rule unchanged; "
                    "no v5 primary runs exist to pool.",
    "frozen_on": "2026-12-23",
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
    "model_note": "lite = continuity with the 2026-12-22 messy A/B; "
                  "gemini-3.5-flash = stronger model, availability "
                  "verified via the models list on the existing "
                  "connector 2026-12-22. No model substitution "
                  "mid-campaign; a substitute is a new campaign.",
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
        "tokens summed over turns, wall seconds, turns used",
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
                     "pilot may lower them). Sized ~2-3x the worst "
                     "2026-12-22 B token run (314,523 summed over "
                     "turns) and >8x its wall, so they should not "
                     "bind; a cap hit is recorded, scored as-is, "
                     "and included, like the turn limit. Wall cap "
                     "is checked between turns, so one in-flight "
                     "API call (240s timeout) or command (180s) "
                     "can overshoot it.",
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
        "aggregate": "python3 evals/benefit_frozen/campaign.py "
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
               "scorers validated 100% on reference/ and near-zero "
               "on an empty workspace before freezing",
    "bootstrap": {"resamples": 10000, "seed": 20261222},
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
              "campaign.py", "schedule.json", "README.md")]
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
    # The messy scorer itself (the adapter relays it).
    paths.append(REPO / "evals" / "ab_messy_reconcile" / "scorer.py")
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
