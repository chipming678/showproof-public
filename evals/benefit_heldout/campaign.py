#!/usr/bin/env python3
"""Campaign execution for the benefit-heldout A/B protocol.

One command surface for the whole 96-run campaign: plan/shard the
frozen schedule for parallel workers, run it with resume and
exclusion handling, estimate tokens/time from pilot runs, and
aggregate. Default action is plan (no model calls); --run is the
only action that calls a model, via harness.py per slot.

Layout under --root CAMPAIGN_DIR:
  campaign-pin.json                 treatment pin (first primary B)
  pilot-pin.json                    pilot-only pin (never primary)
  runs/<task>/<model>/r<rep>-<arm>/attempt-<n>/   primary attempts
  pilot/<task>/<model>/r<label>-<arm>/attempt-<n>/ pilot attempts
  aggregate.md / aggregate.json     written by --aggregate

Sharding: --shard i/n partitions by (task, model, replicate) pair, greedily
balanced, so every shard mixes tasks/models/arms and the
counterbalanced AB/BA order inside a pair stays with one worker.
--task/--model/--arm (repeatable) carve out whole cells instead
or as well. Workers are separate processes sharing --root (pin
creation is atomic in harness.py), or one process with --workers.

Resume: a slot with a non-excluded primary run.json is done and
skipped. Excluded attempts (API error / 429 / harness crash) and
incomplete attempt dirs (no run.json) are kept on disk and the
slot reruns fresh into the next attempt-N dir, up to the frozen
max attempts per slot. A scorer error, freeze mismatch, or pin
mismatch stops the campaign. Per-run token/wall caps are the
frozen ceilings in freeze.py; primary cap hits are included as
scored, never rerun for cost.

  python3 campaign.py --root /tmp/benefit                 # plan
  python3 campaign.py --root /tmp/benefit --shard 0/4     # shard plan
  python3 campaign.py --root /tmp/benefit --pilot --run \\
      --model gemini-3.1-flash-lite                       # 8 pilot runs
  python3 campaign.py --root /tmp/benefit \\
      --estimate-from /tmp/benefit/pilot --workers 4
  python3 campaign.py --root /tmp/benefit --run --workers 4
  python3 campaign.py --root /tmp/benefit --aggregate
"""

import argparse
import importlib.util
import os
import json
import statistics
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


freeze = _load("benefit_freeze_campaign", "freeze.py")
aggregate = _load("benefit_aggregate_campaign", "aggregate.py")

STOP_REASONS = ("scorer_error_stop_campaign",)
# Single source: the frozen protocol constant, not a copy here.
MAX_API_ERROR_ATTEMPTS = freeze.PROTOCOL["execution"][
    "max_api_error_attempts_per_slot"]

# Slot-level backoff between attempts (seconds, indexed by the
# attempt about to start minus 2). In-call retry in harness.py
# already waits out short quota/outage windows; this stops a
# slot from burning its remaining attempts immediately after
# that, as happened to 22/96 slots in the 2026-12-22 v2
# campaign. Exhausted slots stay resumable: rerun --run with a
# higher --max-attempts after the quota window resets; old
# attempts are never overwritten.
SLOT_RETRY_DELAYS = (120, 300)


def filter_slots(slots, tasks=None, models=None, arms=None):
    return [s for s in slots
            if (not tasks or s["task"] in tasks)
            and (not models or s["model"] in models)
            and (not arms or s["arm"] in arms)]


def shard_slots(slots, index, count):
    """Pair-unit balanced shard; disjoint and complete."""
    if count < 1 or not 0 <= index < count:
        raise ValueError(f"bad shard {index}/{count}")
    # Greedy pair assignment: each pair goes to the shard with
    # the fewest pairs, then fewest of this task/model, so shards
    # balance task/model/arm instead of inheriting schedule blocks.
    pairs = []
    for slot in slots:
        key = (slot["task"], slot["model"], slot["replicate"])
        if key not in pairs:
            pairs.append(key)
    assigned = [[] for _ in range(count)]
    for key in pairs:
        target = min(range(count), key=lambda i: (
            len(assigned[i]),
            sum(1 for k in assigned[i] if k[0] == key[0]),
            sum(1 for k in assigned[i] if k[1] == key[1]),
            i))
        assigned[target].append(key)
    mine = set(assigned[index])
    return [s for s in slots
            if (s["task"], s["model"], s["replicate"]) in mine]


def pilot_slots(slots, label="pilot"):
    """One replicate per task/model/arm, labelled as pilot."""
    out, seen = [], set()
    for slot in slots:
        key = (slot["task"], slot["model"], slot["arm"])
        if key in seen:
            continue
        seen.add(key)
        out.append({**slot, "replicate": label,
                    "slot": f"{slot['task']}/{slot['model']}"
                            f"/r{label}/{slot['arm']}"})
    return out


def slot_dir(root, slot, pilot=False):
    base = Path(root) / ("pilot" if pilot else "runs")
    return (base / slot["task"] / slot["model"]
            / f"r{slot['replicate']}-{slot['arm']}")


def attempt_dirs(root, slot, pilot=False):
    base = slot_dir(root, slot, pilot)
    if not base.is_dir():
        return []
    def num(path):
        try:
            return int(path.name.split("-", 1)[1])
        except Exception:
            return 0
    return sorted((p for p in base.glob("attempt-*") if p.is_dir()),
                  key=num)


def read_run(attempt):
    path = Path(attempt) / "run.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def atomic_write_text(path, text):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def current_freeze_sha256():
    return freeze.sha256(HERE / "freeze.json")


def run_mismatch(slot, run, pilot=False):
    """Why an on-disk run must not count for this slot, or None.

    Resume must never pool a run from another slot, another
    freeze version, or a copied/misplaced run.json: that stops
    the campaign (fresh root), it is not silently skipped or
    rerun over. A non-excluded run must carry the current
    freeze hash; excluded attempts from an older freeze also
    stop, so their budget cannot carry into a new protocol.
    """
    if not run:
        return None
    if run.get("slot") != slot["slot"]:
        return (f"run identity mismatch: {run.get('slot')!r} "
                f"is not slot {slot['slot']!r}; use a fresh root")
    for key in ("task", "arm", "model"):
        if key in run and run[key] != slot[key]:
            return (f"run identity mismatch on {key}: "
                    f"{run[key]!r} != {slot[key]!r}; fresh root")
    if "replicate" in run and str(run["replicate"]) != str(
            slot["replicate"]):
        return ("run identity mismatch on replicate: "
                f"{run['replicate']!r} != {slot['replicate']!r}")
    if bool(run.get("pilot")) != pilot:
        return "run identity mismatch on pilot flag; fresh root"
    recorded = run.get("freeze_sha256")
    if recorded is not None and recorded != current_freeze_sha256():
        return ("freeze mismatch: existing run was recorded "
                "under a different freeze manifest; runs are "
                "not resumable or poolable across freezes, "
                "use a fresh root")
    if not run.get("excluded_reason") and recorded is None:
        return ("run identity mismatch: non-excluded run has "
                "no freeze_sha256; use a fresh root")
    return None


def slot_status(root, slot, max_attempts, pilot=False):
    """done / rerun / exhausted / stop, from attempt dirs on disk."""
    attempts = attempt_dirs(root, slot, pilot)
    runs = [(a, read_run(a)) for a in attempts]
    for attempt, run in runs:
        mismatch = run_mismatch(slot, run, pilot)
        if mismatch:
            return {"slot": slot["slot"], "status": "stop",
                    "reason": mismatch,
                    "attempts": len(attempts),
                    "next_attempt": None}
    for attempt, run in runs:
        if run and run.get("excluded_reason") in STOP_REASONS:
            return {"slot": slot["slot"], "status": "stop",
                    "reason": run["excluded_reason"],
                    "attempts": len(attempts),
                    "next_attempt": None}
    for attempt, run in runs:
        if run and not run.get("excluded_reason") \
                and bool(run.get("pilot")) == pilot:
            return {"slot": slot["slot"], "status": "done",
                    "reason": None, "attempts": len(attempts),
                    "next_attempt": None,
                    "run_json": str(attempt / "run.json")}
    api_errors = sum(
        1 for _, r in runs
        if r and r.get("excluded_reason") == "api_error")
    if api_errors >= MAX_API_ERROR_ATTEMPTS or (
            len(attempts) - api_errors >= max_attempts):
        return {"slot": slot["slot"], "status": "exhausted",
                "reason": "all attempts excluded or incomplete",
                "attempts": len(attempts), "next_attempt": None}
    reason = "missing" if not attempts else (
        "excluded" if any(r and r.get("excluded_reason")
                          for _, r in runs) else "incomplete")
    return {"slot": slot["slot"], "status": "rerun",
            "reason": reason, "attempts": len(attempts),
            "next_attempt": len(attempts) + 1}


def plan(root, slots, max_attempts, pilot=False):
    statuses = [slot_status(root, s, max_attempts, pilot)
                for s in slots]
    by = {}
    for key in ("task", "model", "arm"):
        by[key] = {v: sum(1 for s in slots if s[key] == v)
                   for v in sorted({s[key] for s in slots})}
    return {
        "slots": len(slots), "by": by,
        "status_counts": {v: sum(1 for s in statuses
                                 if s["status"] == v)
                          for v in ("done", "rerun", "exhausted",
                                    "stop")},
        "caps": {
            "max_total_tokens":
                freeze.PROTOCOL["execution"]
                ["max_total_tokens_per_run"],
            "max_wall_seconds":
                freeze.PROTOCOL["execution"]
                ["max_wall_seconds_per_run"],
            "max_attempts_per_slot": max_attempts,
        },
        "statuses": statuses,
    }


def estimate(pilot_runs, slots, workers=1):
    """Extrapolate tokens/wall from pilot runs to the schedule.

    Per (task, model, arm) pilot median, falling back to
    (task, arm), then arm, then all pilots. Cap-hit and excluded
    pilots are censored observations and are dropped, with the
    count reported. Tokens are summed-over-turns, as recorded.
    """
    usable = [r for r in pilot_runs
              if not r.get("excluded_reason") and not r.get("cap_hit")]
    dropped = len(pilot_runs) - len(usable)
    if not usable:
        return {"error": "no usable pilot runs (all excluded or "
                         "cap-hit); run a pilot first",
                "pilot_runs": len(pilot_runs), "dropped": dropped}

    def medians(keyfn):
        groups = {}
        for run in usable:
            groups.setdefault(keyfn(run), []).append(run)
        return {k: {
            "tokens": statistics.median(
                r["tokens_summed_over_turns"]["total"] for r in v),
            "wall": statistics.median(
                r["wall_seconds"] for r in v),
            "n": len(v)} for k, v in groups.items()}

    by_cell = medians(lambda r: (r["task"], r["model"], r["arm"]))
    by_task_arm = medians(lambda r: (r["task"], r["arm"]))
    by_arm = medians(lambda r: r["arm"])
    overall = medians(lambda r: "all")["all"]

    total_tokens = total_wall = 0.0
    fallback_slots = 0
    per_arm = {arm: {"slots": 0, "tokens": 0.0, "wall": 0.0}
               for arm in "ab"}
    for slot in slots:
        est = (by_cell.get((slot["task"], slot["model"],
                            slot["arm"]))
               or by_task_arm.get((slot["task"], slot["arm"]))
               or by_arm.get(slot["arm"]) or overall)
        if (slot["task"], slot["model"], slot["arm"]) not in by_cell:
            fallback_slots += 1
        total_tokens += est["tokens"]
        total_wall += est["wall"]
        per_arm[slot["arm"]]["slots"] += 1
        per_arm[slot["arm"]]["tokens"] += est["tokens"]
        per_arm[slot["arm"]]["wall"] += est["wall"]
    return {
        "pilot_runs": len(pilot_runs), "usable_pilot_runs":
            len(usable), "dropped_censored": dropped,
        "slots_estimated": len(slots),
        "slots_using_fallback_median": fallback_slots,
        "estimated_total_tokens_summed_over_turns":
            round(total_tokens),
        "estimated_serial_wall_seconds": round(total_wall, 1),
        "workers": workers,
        "estimated_parallel_wall_seconds":
            round(total_wall / max(1, workers), 1),
        "per_arm": {arm: {"slots": v["slots"],
                          "tokens": round(v["tokens"]),
                          "wall_seconds": round(v["wall"], 1)}
                    for arm, v in per_arm.items()},
        "note": "medians from pilot; parallel wall assumes workers "
                "never idle and no 429/exclusion reruns, so treat "
                "it as a floor",
    }


def harness_command(root, slot, attempt, pilot=False,
                    max_total_tokens=None, max_wall_seconds=None,
                    credential_helper=None, credentials=None):
    # Pilot pins separately: a pilot B run must not create the
    # primary treatment pin, or any skill edit between pilot
    # and primary would poison the campaign root (and a fresh
    # root would need a new pilot, which would pin again).
    pin_name = "pilot-pin.json" if pilot else "campaign-pin.json"
    cmd = [sys.executable, str(HERE / "harness.py"),
           "--task", slot["task"], "--arm", slot["arm"],
           "--model", slot["model"],
           "--replicate", str(slot["replicate"]),
           "--campaign-pin", str(Path(root) / pin_name),
           "--out", str(attempt)]
    if pilot:
        cmd.append("--pilot")
        if max_total_tokens:
            cmd += ["--max-total-tokens", str(max_total_tokens)]
        if max_wall_seconds:
            cmd += ["--max-wall-seconds", str(max_wall_seconds)]
    if credential_helper:
        cmd += ["--credential-helper", credential_helper]
    if credentials:
        cmd += ["--credentials", credentials]
    return cmd


def run_slot(root, slot, max_attempts, pilot=False, stop=None,
             runner=subprocess.run, sleep=time.sleep,
             retry_delays=SLOT_RETRY_DELAYS, **kwargs):
    """Run one slot to done/exhausted/stop, resuming from disk."""
    while True:
        if stop is not None and stop.is_set():
            return {"slot": slot["slot"], "status": "stopped",
                    "reason": "campaign stop signal"}
        status = slot_status(root, slot, max_attempts, pilot)
        if status["status"] != "rerun":
            if status["status"] == "stop" and stop is not None:
                stop.set()
            return status
        if status["attempts"] and retry_delays:
            delay = retry_delays[min(status["attempts"] - 1,
                                     len(retry_delays) - 1)]
            # Resume after a long pause (quota reset, next day)
            # has already waited: do not sleep again.
            existing = attempt_dirs(root, slot, pilot)
            if existing:
                age = time.time() - max(
                    a.stat().st_mtime for a in existing)
                if age >= delay:
                    delay = 0
            if delay:
                print(f"{slot['slot']}: backing off {delay:g}s "
                      f"before attempt-{status['next_attempt']}",
                      flush=True)
                sleep(delay)
        attempt = (slot_dir(root, slot, pilot)
                   / f"attempt-{status['next_attempt']}")
        attempt.parent.mkdir(parents=True, exist_ok=True)
        caps = freeze.PROTOCOL["execution"]
        timeout = caps["max_wall_seconds_per_run"] + 900
        try:
            result = runner(
                harness_command(root, slot, attempt, pilot, **kwargs),
                capture_output=True, text=True, timeout=timeout)
            output = (result.stdout or "") + (result.stderr or "")
            returncode = result.returncode
        except subprocess.TimeoutExpired:
            output, returncode = "campaign runner timeout", None
        run = read_run(attempt)
        if run is None:
            # Harness refused (freeze/pin/credential) or crashed
            # before writing run.json. Refusals stop the campaign;
            # a crash is an excluded attempt and reruns fresh.
            if any(marker in output for marker in (
                    "freeze mismatch", "campaign pin mismatch",
                    "external runner", "no credential")):
                if stop is not None:
                    stop.set()
                return {"slot": slot["slot"], "status": "stop",
                        "reason": output.strip().splitlines()[-1]
                        if output.strip() else "harness refused"}
            # Leave a marker so resume counts this attempt and the
            # aggregator records the exclusion.
            attempt.mkdir(parents=True, exist_ok=True)
            atomic_write_text(attempt / "run.json", json.dumps({
                "task": slot["task"], "arm": slot["arm"],
                "model": slot["model"],
                "replicate": str(slot["replicate"]),
                "pilot": pilot, "slot": slot["slot"],
                "freeze_sha256": current_freeze_sha256(),
                "excluded_reason": "harness_crash",
                "harness_returncode": returncode,
                "error": output.strip()[-2000:],
            }, indent=2) + "\n")
        print(f"{slot['slot']} attempt-{status['next_attempt']}: "
              f"rc={returncode}", flush=True)


def missing_pilot_models(root, slots):
    """Models in slots with no completed pilot run under root.

    The 2026-12-22 v2 campaign piloted only the lite model;
    gemini-3.5-flash then returned empty replies for all 31
    completed primary runs, discovered only in aggregate. A
    primary campaign must first show each model can produce a
    usable reply in this harness.
    """
    wanted = sorted({s["model"] for s in slots})
    pilot_root = Path(root) / "pilot"
    done = set()
    if pilot_root.is_dir():
        for path in pilot_root.rglob("run.json"):
            run = read_run(path.parent)
            if (run and run.get("pilot")
                    and not run.get("excluded_reason")
                    and run.get("freeze_sha256")
                    == current_freeze_sha256()
                    and run.get("turns_used", 0) >= 1):
                done.add(run.get("model"))
    return [m for m in wanted if m not in done]


def run_campaign(root, slots, max_attempts, workers=1, pilot=False,
                 **kwargs):
    stop = threading.Event()
    # A pre-existing scorer error stops before any new model call.
    for slot in slots:
        if slot_status(root, slot, max_attempts,
                       pilot)["status"] == "stop":
            stop.set()
            break
    if workers <= 1:
        results = [run_slot(root, s, max_attempts, pilot, stop,
                            **kwargs) for s in slots]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(
                lambda s: run_slot(root, s, max_attempts, pilot,
                                   stop, **kwargs), slots))
    return {"results": results,
            "status_counts": {v: sum(1 for r in results
                                     if r["status"] == v)
                              for v in ("done", "exhausted", "stop",
                                        "stopped")}}


def aggregate_campaign(root):
    runs = aggregate.load_runs([str(Path(root) / "runs"),
                                str(Path(root) / "pilot")])
    result = aggregate.summarize(runs, schedule=freeze.schedule())
    Path(root).mkdir(parents=True, exist_ok=True)
    atomic_write_text(Path(root) / "aggregate.md",
                      aggregate.markdown(result))
    atomic_write_text(Path(root) / "aggregate.json",
                      json.dumps(result, indent=2) + "\n")
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True,
                    help="campaign dir (runs/, pilot/, pin, aggregate)")
    ap.add_argument("--shard", default=None,
                    help="i/n pair-balanced shard for this worker")
    ap.add_argument("--task", action="append", default=None)
    ap.add_argument("--model", action="append", default=None)
    ap.add_argument("--arm", action="append", choices="ab",
                    default=None)
    ap.add_argument("--workers", type=int, default=1,
                    help="parallel slots in this process (2-4 "
                         "recommended; watch 429s)")
    ap.add_argument("--max-attempts", type=int, default=None,
                    help="default: frozen max attempts per slot")
    ap.add_argument("--pilot", action="store_true",
                    help="pilot slots: one replicate per "
                         "task/model/arm, excluded from primary")
    ap.add_argument("--pilot-label", default="pilot")
    ap.add_argument("--max-total-tokens", type=int, default=None,
                    help="pilot only: lower the token cap")
    ap.add_argument("--max-wall-seconds", type=float, default=None,
                    help="pilot only: lower the wall cap")
    ap.add_argument("--credential-helper", default=None)
    ap.add_argument("--credentials", default=None)
    ap.add_argument("--estimate-from", default=None,
                    help="pilot dir (or run dirs) to estimate from")
    ap.add_argument("--aggregate", action="store_true",
                    help="write aggregate.md/json under --root")
    ap.add_argument("--skip-pilot-check", action="store_true",
                    help="run primary slots without a completed "
                         "pilot per model (not recommended: an "
                         "unpiloted model can fail empty for a "
                         "whole campaign)")
    ap.add_argument("--run", action="store_true",
                    help="actually run slots (default: plan only)")
    args = ap.parse_args()

    if (args.max_total_tokens or args.max_wall_seconds) \
            and not args.pilot:
        raise SystemExit("cap overrides are pilot-only; primary "
                         "caps are frozen (see freeze.py)")
    frozen_attempts = freeze.PROTOCOL["execution"][
        "max_attempts_per_slot"]
    if args.max_attempts is not None and (
            args.max_attempts < frozen_attempts):
        raise SystemExit(
            f"--max-attempts must be >= the frozen "
            f"{frozen_attempts} (it may only be raised to resume "
            "exhausted slots, never lowered to truncate a slot)")
    max_attempts = args.max_attempts or frozen_attempts
    slots = filter_slots(freeze.schedule(), args.task, args.model,
                         args.arm)
    if args.pilot:
        slots = pilot_slots(slots, args.pilot_label)
    if args.shard:
        try:
            index, count = (int(x) for x in args.shard.split("/"))
        except Exception:
            raise SystemExit("--shard must look like 0/4")
        slots = shard_slots(slots, index, count)
    if not slots:
        raise SystemExit("no slots match the filters/shard")

    if args.aggregate:
        result = aggregate_campaign(args.root)
        print(aggregate.markdown(result))
        print(f"wrote {args.root}/aggregate.md and aggregate.json")
        return 0
    if args.estimate_from:
        pilot_runs = aggregate.load_runs([args.estimate_from])
        remaining = [s for s in slots
                     if slot_status(args.root, s, max_attempts)
                     ["status"] == "rerun"] if not args.pilot else slots
        print(json.dumps(estimate(pilot_runs, remaining,
                                  args.workers), indent=2))
        return 0
    if not args.run:
        print(json.dumps(plan(args.root, slots, max_attempts,
                              args.pilot), indent=2))
        return 0
    if freeze.check() != 0:
        raise SystemExit("freeze mismatch: refusing to run; see above")
    if not args.pilot and not args.skip_pilot_check:
        missing = missing_pilot_models(args.root, slots)
        if missing:
            raise SystemExit(
                "refusing primary run: no completed pilot for "
                + ", ".join(missing)
                + "; pilot each model first (--pilot --run "
                  "--model MODEL) or pass --skip-pilot-check")
    outcome = run_campaign(
        args.root, slots, max_attempts, workers=args.workers,
        pilot=args.pilot,
        max_total_tokens=args.max_total_tokens,
        max_wall_seconds=args.max_wall_seconds,
        credential_helper=args.credential_helper,
        credentials=args.credentials)
    print(json.dumps(outcome, indent=2))
    print("aggregate: python3 evals/benefit_heldout/campaign.py "
          f"--root {args.root} --aggregate")
    return 1 if outcome["status_counts"]["stop"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
