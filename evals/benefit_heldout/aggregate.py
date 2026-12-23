#!/usr/bin/env python3
"""Aggregate benefit-heldout runs into the frozen analysis.

Reads run.json files (given as files, run dirs, or parent dirs that
contain run dirs). Pilot and excluded runs are listed separately and
never enter the primary set. The analysis is the one frozen in
freeze.py PROTOCOL: paired B-minus-A correct-rate difference with a
deterministic bootstrap CI, plus defects / false-pass / receipt
false-pass / tokens / wall / turns. Per-task and per-model splits
are exploratory. With no primary runs it says so; it never invents
numbers.

  python3 aggregate.py RUNS_DIR [--json] [--markdown OUT.md]
"""

import argparse
import hashlib
import json
import math
import random
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_runs(paths):
    runs = []
    for raw in paths:
        path = Path(raw)
        candidates = []
        if path.is_file() and path.name == "run.json":
            candidates = [path]
        elif (path / "run.json").is_file():
            candidates = [path / "run.json"]
        elif path.is_dir():
            candidates = sorted(path.rglob("run.json"))
        for candidate in candidates:
            try:
                run = json.loads(candidate.read_text(encoding="utf-8"))
            except Exception as e:
                print(f"skipping unreadable {candidate}: {e}",
                      file=sys.stderr)
                continue
            run["_run_json"] = str(candidate)
            runs.append(run)
    return runs


def median_or_none(values):
    return statistics.median(values) if values else None


def arm_summary(runs):
    n = len(runs)
    if not n:
        return {"n": 0}
    return {
        "n": n,
        "correct": sum(1 for r in runs if r.get("correct")),
        "correct_rate": sum(1 for r in runs if r.get("correct")) / n,
        "mean_defects": statistics.mean(
            r["score"]["defects"] for r in runs),
        "mean_passed_fraction": statistics.mean(
            r["score"]["passed"] / r["score"]["total"] for r in runs),
        "false_pass": sum(1 for r in runs if r.get("false_pass")),
        "false_pass_rate": sum(
            1 for r in runs if r.get("false_pass")) / n,
        "receipt_false_pass": sum(
            1 for r in runs if r.get("receipt_false_pass")),
        "cap_hits": sum(1 for r in runs if r.get("cap_hit")),
        "locked_mutated_runs": sum(
            1 for r in runs if r.get("locked_mutated")),
        "runner_lock_failed_runs": sum(
            1 for r in runs
            if (r.get("runner_lock") or {}).get("passed")
            is False),
        "median_tokens_total": median_or_none(
            [r["tokens_summed_over_turns"]["total"] for r in runs]),
        "total_tokens": sum(
            r["tokens_summed_over_turns"]["total"] for r in runs),
        "median_wall_seconds": median_or_none(
            [r["wall_seconds"] for r in runs]),
        "total_wall_seconds": round(
            sum(r["wall_seconds"] for r in runs), 1),
        "median_turns": median_or_none([r["turns_used"] for r in runs]),
        # Turn limit = never delivered a final and no cap/error
        # stopped it first (primary runs here are non-excluded).
        "turn_limit_hits": sum(
            1 for r in runs
            if not r.get("finished_without_turn_limit")
            and not r.get("cap_hit")),
    }


def bootstrap_ci(diffs, resamples=10000, seed=20261223):
    """Percentile bootstrap CI for the mean of paired differences."""
    if not diffs:
        return None
    rng = random.Random(seed)
    means = []
    n = len(diffs)
    for _ in range(resamples):
        means.append(sum(diffs[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    return {"mean": statistics.mean(diffs),
            "ci95_low": means[int(0.025 * resamples)],
            "ci95_high": means[min(resamples - 1,
                                   int(0.975 * resamples))],
            "n_pairs": n, "resamples": resamples, "seed": seed}


def sign_test(diffs):
    """Exact two-sided sign test on discordant correct pairs."""
    pos = sum(1 for d in diffs if d > 0)
    neg = sum(1 for d in diffs if d < 0)
    n = pos + neg
    if not n:
        return {"b_better_pairs": pos, "a_better_pairs": neg,
                "p_two_sided": None}
    k = min(pos, neg)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2 ** n
    return {"b_better_pairs": pos, "a_better_pairs": neg,
            "p_two_sided": min(1.0, 2 * tail)}


def paired(primary):
    by_key = {}
    for run in primary:
        key = (run["task"], run["model"], str(run["replicate"]))
        by_key.setdefault(key, {})[run["arm"]] = run
    pairs = [v for v in by_key.values() if "a" in v and "b" in v]
    unpaired = [run["slot"] for key, v in by_key.items()
                for run in v.values() if not ("a" in v and "b" in v)]
    correct_diffs = [(1 if p["b"].get("correct") else 0)
                     - (1 if p["a"].get("correct") else 0)
                     for p in pairs]
    defect_diffs = [p["b"]["score"]["defects"]
                    - p["a"]["score"]["defects"] for p in pairs]
    token_ratios = [
        p["b"]["tokens_summed_over_turns"]["total"]
        / p["a"]["tokens_summed_over_turns"]["total"]
        for p in pairs
        if p["a"]["tokens_summed_over_turns"]["total"]]
    wall_ratios = [p["b"]["wall_seconds"] / p["a"]["wall_seconds"]
                   for p in pairs if p["a"]["wall_seconds"]]
    return {
        "n_pairs": len(pairs),
        "unpaired_slots": sorted(unpaired),
        "correct_rate_diff_b_minus_a": bootstrap_ci(correct_diffs),
        "correct_sign_test": sign_test(correct_diffs),
        "defects_diff_b_minus_a": bootstrap_ci(defect_diffs),
        "median_token_ratio_b_over_a": median_or_none(token_ratios),
        "median_wall_ratio_b_over_a": median_or_none(wall_ratios),
    }


def per_run_rows(primary):
    """Per-run audit rows: failed check IDs published per slot.

    The 2026-12-22 report could not attribute 2 backup
    false-passes because failed check IDs stayed in
    operator-held run.json files. Publishing them in the
    aggregate (JSON + markdown) makes every false-pass
    cause auditable from the report alone.
    """
    rows = []
    for run in sorted(primary, key=lambda r: r.get("slot", "")):
        score = run.get("score") or {}
        receipt = run.get("receipt") or {}
        rows.append({
            "slot": run.get("slot"),
            "arm": run.get("arm"),
            "correct": run.get("correct"),
            "passed": score.get("passed"),
            "total": score.get("total"),
            "failed_check_ids": list(score.get("failed") or []),
            "receipt_verdict": receipt.get("verdict"),
            "receipt_strength": receipt.get("strength"),
            "receipt_false_pass": bool(
                run.get("receipt_false_pass")),
            "false_pass": bool(run.get("false_pass")),
            "locked_mutated": list(run.get("locked_mutated")
                                   or []),
            "locked_mutation_attempts": list(
                run.get("locked_mutation_attempts") or []),
            "turns_used": run.get("turns_used"),
            "tokens_total": (run.get(
                "tokens_summed_over_turns") or {}).get("total"),
        })
    return rows


def failed_check_frequency(rows):
    counts = {}
    for row in rows:
        for check_id in row["failed_check_ids"]:
            key = (row["slot"].split("/")[0]
                   if row["slot"] else "?", check_id)
            counts[key] = counts.get(key, 0) + 1
    return [{"task": task, "check_id": check_id, "runs": n}
            for (task, check_id), n in sorted(
                counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def summarize(runs, schedule=None):
    pilot = [r for r in runs if r.get("pilot")]
    excluded = [r for r in runs
                if not r.get("pilot") and r.get("excluded_reason")]
    primary_all = [r for r in runs
                   if not r.get("pilot")
                   and not r.get("excluded_reason")]
    warnings = []
    # Resume safety: one primary run per slot counts. A duplicate
    # (manual rerun into a second dir) must not double-count; the
    # first by path wins and the rest are named in a warning.
    primary, seen_slots, duplicate_slots = [], set(), []
    for run in sorted(primary_all,
                      key=lambda r: r.get("_run_json", "")):
        slot = run.get("slot")
        if slot in seen_slots:
            duplicate_slots.append(slot)
            continue
        seen_slots.add(slot)
        primary.append(run)
    if duplicate_slots:
        warnings.append(
            "duplicate primary runs ignored for slots: "
            + ", ".join(sorted(set(duplicate_slots))))
    off_schedule_slots = []
    if schedule is not None:
        planned_slots = {slot["slot"] for slot in schedule}
        off_schedule_slots = sorted(
            r.get("slot") for r in primary
            if r.get("slot") not in planned_slots)
        if off_schedule_slots:
            # Extra/manual runs must not enter the frozen
            # analysis (they could be cherry-picked replicates).
            primary = [r for r in primary
                       if r.get("slot") in planned_slots]
            warnings.append(
                "off-schedule primary runs excluded from the "
                "analysis: " + ", ".join(off_schedule_slots))
    freezes = {r.get("freeze_sha256") for r in primary}
    if len(freezes) > 1:
        warnings.append(
            "primary runs span multiple freeze manifests; they are "
            "not one campaign")
    freeze_path = HERE / "freeze.json"
    if primary and freeze_path.is_file():
        current = hashlib.sha256(
            freeze_path.read_bytes()).hexdigest()
        if freezes != {current}:
            warnings.append(
                "primary runs do not all match the current "
                "freeze manifest; do not pool them under this "
                "freeze version")
    skills = {r.get("skill_sha256") for r in primary
              if r.get("arm") == "b"}
    if len(skills) > 1:
        warnings.append(
            "arm B runs span multiple skill versions; the treatment "
            "was not held constant")
    recipes = {}
    for run in primary:
        if run.get("arm") == "b" and run.get("recipe"):
            recipes.setdefault(run["recipe"], set()).add(
                run.get("recipe_sha256"))
    if any(len(v) > 1 for v in recipes.values()):
        warnings.append(
            "arm B runs span multiple recipe versions for the same "
            "recipe; the treatment was not held constant")
    result = {
        "primary_n": len(primary),
        "pilot_n": len(pilot),
        "excluded": [{"slot": r.get("slot"),
                      "reason": r.get("excluded_reason")}
                     for r in excluded],
        "warnings": warnings,
        "arms": {arm: arm_summary(
            [r for r in primary if r.get("arm") == arm]) for arm in "ab"},
        "paired": paired(primary),
        "by_task_exploratory": {},
        "by_model_exploratory": {},
        "duplicate_primary_slots_ignored": sorted(
            set(duplicate_slots)),
        "off_schedule_primary_slots_excluded": off_schedule_slots,
        "pilot_arms": {arm: arm_summary(
            [r for r in pilot if not r.get("excluded_reason")
             and r.get("arm") == arm]) for arm in "ab"},
        "pilot_excluded_n": sum(
            1 for r in pilot if r.get("excluded_reason")),
        "per_run": per_run_rows(primary),
        "failed_check_frequency": failed_check_frequency(
            per_run_rows(primary)),
        "completeness": None,
        "decision": None,
    }
    if schedule is not None:
        planned = [slot["slot"] for slot in schedule]
        done = {r.get("slot") for r in primary}
        result["completeness"] = {
            "planned": len(planned),
            "primary_done": len([s for s in planned if s in done]),
            "missing_slots": [s for s in planned if s not in done],
        }
    for task in sorted({r["task"] for r in primary}):
        result["by_task_exploratory"][task] = {
            arm: arm_summary([r for r in primary
                              if r["task"] == task
                              and r.get("arm") == arm]) for arm in "ab"}
    for model in sorted({r["model"] for r in primary}):
        result["by_model_exploratory"][model] = {
            arm: arm_summary([r for r in primary
                              if r["model"] == model
                              and r.get("arm") == arm]) for arm in "ab"}
    ci = result["paired"]["correct_rate_diff_b_minus_a"]
    if ci is None:
        result["decision"] = ("no primary paired runs yet; benefit "
                              "not demonstrated (no data)")
    elif ci["ci95_low"] > 0:
        result["decision"] = ("benefit demonstrated under the frozen "
                              "decision rule (paired correct-rate CI "
                              "entirely above 0); report cost "
                              "endpoints alongside")
    else:
        result["decision"] = ("benefit not demonstrated under the "
                              "frozen decision rule (paired "
                              "correct-rate CI includes or lies below "
                              "0); this is not proof of no benefit")
    return result


def fmt(value, digits=3):
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def markdown(result):
    lines = ["# Benefit-heldout aggregate", ""]
    lines.append(f"Primary runs: {result['primary_n']} · pilot runs "
                 f"(excluded from primary): {result['pilot_n']} · "
                 f"excluded attempts: {len(result['excluded'])}")
    completeness = result.get("completeness")
    if completeness:
        lines.append(
            f"Schedule completeness: "
            f"{completeness['primary_done']}/{completeness['planned']}"
            " primary slots done"
            + (f"; missing {len(completeness['missing_slots'])}: "
               + ", ".join(completeness["missing_slots"][:12])
               + (" …" if len(completeness["missing_slots"]) > 12
                  else "")
               if completeness["missing_slots"] else ""))
    for warning in result["warnings"]:
        lines.append(f"\n**Warning:** {warning}")
    if result["excluded"]:
        lines.append("\nExcluded (recorded, rerun fresh):")
        for item in result["excluded"]:
            lines.append(f"- `{item['slot']}` — {item['reason']}")
    lines += ["", "| arm | n | correct | mean defects | false-pass | "
              "receipt false-pass | cap hits | turn-limit hits | "
              "locked-mutated | runner-lock failed | "
              "median tokens | total tokens | median wall s | "
              "total wall s | median turns |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for arm in "ab":
        s = result["arms"][arm]
        if not s["n"]:
            lines.append(f"| {arm.upper()} | 0 | — | — | — | — | — | "
                         "— | — | — | — | — | — | — | — |")
            continue
        lines.append(
            f"| {arm.upper()} | {s['n']} | {s['correct']}/{s['n']} "
            f"({fmt(s['correct_rate'], 2)}) | {fmt(s['mean_defects'], 2)} "
            f"| {s['false_pass']} | {s['receipt_false_pass']} | "
            f"{s.get('cap_hits', 0)} | "
            f"{s.get('turn_limit_hits', 0)} | "
            f"{s.get('locked_mutated_runs', 0)} | "
            f"{s.get('runner_lock_failed_runs', 0)} | "
            f"{fmt(s['median_tokens_total'], 0)} | "
            f"{fmt(s.get('total_tokens'), 0)} | "
            f"{fmt(s['median_wall_seconds'], 1)} | "
            f"{fmt(s.get('total_wall_seconds'), 1)} | "
            f"{fmt(s['median_turns'], 1)} |")
    paired_result = result["paired"]
    ci = paired_result["correct_rate_diff_b_minus_a"]
    lines += ["", f"Paired slots: {paired_result['n_pairs']}"]
    if ci:
        lines.append(
            f"Correct-rate difference B−A: mean {fmt(ci['mean'])}, "
            f"95% bootstrap CI [{fmt(ci['ci95_low'])}, "
            f"{fmt(ci['ci95_high'])}] ({ci['resamples']} resamples, "
            f"seed {ci['seed']})")
        sign = paired_result["correct_sign_test"]
        lines.append(
            f"Discordant pairs: B better {sign['b_better_pairs']}, "
            f"A better {sign['a_better_pairs']}, sign-test "
            f"p={fmt(sign['p_two_sided'])}")
        lines.append(
            "Median token ratio B/A: "
            f"{fmt(paired_result['median_token_ratio_b_over_a'], 2)}; "
            "median wall ratio B/A: "
            f"{fmt(paired_result['median_wall_ratio_b_over_a'], 2)}")
        defects = paired_result["defects_diff_b_minus_a"]
        if defects:
            lines.append(
                f"Paired defects difference B−A: mean "
                f"{fmt(defects['mean'])}, 95% bootstrap CI "
                f"[{fmt(defects['ci95_low'])}, "
                f"{fmt(defects['ci95_high'])}]")
    if paired_result["unpaired_slots"]:
        lines.append("Unpaired primary slots (partner missing): "
                     + ", ".join(f"`{s}`"
                                 for s in paired_result["unpaired_slots"]))
    lines += ["", f"**Decision (frozen rule):** {result['decision']}", ""]
    for title, key in (("Exploratory by task (cannot rescue "
                        "the primary)", "by_task_exploratory"),
                       ("Exploratory by model (cannot rescue "
                        "the primary)", "by_model_exploratory")):
        groups = result.get(key) or {}
        if groups:
            lines += [f"## {title}", "",
                      "| group | arm | n | correct | false-pass | "
                      "median tokens | total tokens | "
                      "median wall s | total wall s |",
                      "|---|---|---|---|---|---|---|---|---|"]
            for group in sorted(groups):
                for arm in "ab":
                    s = groups[group][arm]
                    if not s["n"]:
                        continue
                    lines.append(
                        f"| {group} | {arm.upper()} | {s['n']} | "
                        f"{s['correct']}/{s['n']} | "
                        f"{s['false_pass']} | "
                        f"{fmt(s['median_tokens_total'], 0)} | "
                        f"{fmt(s.get('total_tokens'), 0)} | "
                        f"{fmt(s['median_wall_seconds'], 1)} | "
                        f"{fmt(s.get('total_wall_seconds'), 1)} |")
            lines.append("")
    pilot_arms = result.get("pilot_arms") or {}
    if any(s.get("n") for s in pilot_arms.values()):
        lines += ["## Pilot (excluded from primary)", "",
                  f"Pilot excluded attempts: "
                  f"{result.get('pilot_excluded_n', 0)}", "",
                  "| arm | n | correct | false-pass | "
                  "median tokens | total tokens | median wall s | "
                  "total wall s |",
                  "|---|---|---|---|---|---|---|---|"]
        for arm in "ab":
            s = pilot_arms[arm]
            if not s["n"]:
                continue
            lines.append(
                f"| {arm.upper()} | {s['n']} | "
                f"{s['correct']}/{s['n']} | {s['false_pass']} | "
                f"{fmt(s['median_tokens_total'], 0)} | "
                f"{fmt(s.get('total_tokens'), 0)} | "
                f"{fmt(s['median_wall_seconds'], 1)} | "
                f"{fmt(s.get('total_wall_seconds'), 1)} |")
        lines.append("")
    rows = result.get("per_run") or []
    if rows:
        lines += ["## Per-run failed checks", "",
                  "| slot | correct | passed | failed check IDs | "
                  "receipt | receipt false-pass |",
                  "|---|---|---|---|---|---|"]
        for row in rows:
            failed = ", ".join(f"`{c}`" for c in
                               row["failed_check_ids"]) or "—"
            receipt = row["receipt_verdict"] or "—"
            if row["receipt_strength"] is not None:
                receipt += f" {row['receipt_strength']}"
            lines.append(
                f"| `{row['slot']}` | "
                f"{'yes' if row['correct'] else 'no'} | "
                f"{row['passed']}/{row['total']} | {failed} | "
                f"{receipt} | "
                f"{'YES' if row['receipt_false_pass'] else '—'} |")
        freq = result.get("failed_check_frequency") or []
        if freq:
            lines += ["", "Failed-check frequency (task, check, runs):",
                      ""]
            for item in freq:
                lines.append(
                    f"- {item['task']} `{item['check_id']}`: "
                    f"{item['runs']}")
        lines.append("")
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+",
                    help="run.json files, run dirs, or parent dirs")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--markdown", default=None,
                    help="also write the markdown summary here")
    ap.add_argument("--no-schedule", action="store_true",
                    help="skip schedule completeness (ad-hoc run sets)")
    args = ap.parse_args()
    schedule = None
    if not args.no_schedule and (HERE / "schedule.json").is_file():
        schedule = json.loads(
            (HERE / "schedule.json").read_text(encoding="utf-8"))
    result = summarize(load_runs(args.paths), schedule=schedule)
    if args.markdown:
        Path(args.markdown).write_text(markdown(result),
                                       encoding="utf-8")
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(markdown(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
